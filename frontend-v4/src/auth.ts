import {isProductionDeployment,runtimeEnvironment} from './runtimeConfig.ts';

export interface CognitoAuthConfig {
  domain: string;
  clientId: string;
  redirectUri: string;
  scopes: string[];
}

export interface AuthSession {
  accessToken: string;
  idToken?: string | null;
  refreshToken?: string | null;
  expiresAt: number;
  subject?: string;
  displayName?: string;
}

export type AuthStatus = 'initializing' | 'anonymous' | 'authenticating' | 'authenticated' | 'expired' | 'error';

export interface AuthSnapshot {
  status: AuthStatus;
  error?: string;
  subject?: string;
  displayName?: string;
  expiresAt?: number;
}

interface AuthTransaction {
  state: string;
  codeVerifier: string;
  redirectUri: string;
  createdAt: number;
}

const TRANSACTION_KEY = 'data-lens-cognito-pkce';
const TRANSACTION_TTL_MS = 10 * 60 * 1000;
const REFRESH_MARGIN_MS = 30_000;

let configOverride: CognitoAuthConfig | undefined;
let activeConfig: CognitoAuthConfig | undefined;
let session: AuthSession | undefined;
let pendingRefresh: {session: AuthSession; token: Promise<string | null>} | undefined;
let snapshot: AuthSnapshot = {status: 'initializing'};
let initialized = false;
let initialization: Promise<void> | undefined;
let sessionExpiredNotice = false;
const listeners = new Set<() => void>();

function emit(next: AuthSnapshot): void {
  snapshot = next;
  for (const listener of listeners) listener();
}

function browserWindow(): (Window & typeof globalThis) | undefined {
  return (globalThis as {window?: Window & typeof globalThis}).window;
}

function normalizeDomain(raw: string, region?: string): string | undefined {
  let value = raw.trim();
  if (!value) return undefined;
  if (!/^https?:\/\//i.test(value)) {
    if (value.includes('.')) {
      // Hostname (for example <prefix>.auth.<region>.amazoncognito.com) or custom domain.
      value = `https://${value}`;
    } else if (region && /^[a-z]{2}(?:-[a-z0-9]+)+-\d+$/.test(region)) {
      value = `https://${value}.auth.${region}.amazoncognito.com`;
    } else {
      return undefined;
    }
  }
  try {
    const url = new URL(value);
    if (url.protocol !== 'https:' || url.pathname.replace(/\/+$/, '') !== '') return undefined;
    return url.origin;
  } catch {
    return undefined;
  }
}

function normalizeScopes(raw?: string): string[] {
  const values = [...new Set((raw?.trim() || 'openid profile email').split(/\s+/).filter(Boolean))];
  return values.length ? values : ['openid', 'profile', 'email'];
}

export function getCognitoAuthConfig(): {config:CognitoAuthConfig}|{error:string} {
  if (configOverride) return {config: configOverride};
  const env = runtimeEnvironment();
  const domain = env.VITE_DATA_LENS_COGNITO_DOMAIN?.trim() ?? '';
  const clientId = env.VITE_DATA_LENS_COGNITO_CLIENT_ID?.trim() ?? '';
  const poolId = env.VITE_DATA_LENS_COGNITO_USER_POOL_ID?.trim() ?? '';
  const region = env.VITE_DATA_LENS_COGNITO_REGION?.trim() || poolId.split('_', 1)[0];
  if (!domain || !clientId) {
    return {error: 'La configuración pública de Cognito está incompleta (dominio y cliente).'};
  }
  if (!/^[A-Za-z0-9_+]{1,128}$/.test(clientId)) {
    return {error: 'El identificador público del cliente Cognito no es válido.'};
  }
  const normalizedDomain = normalizeDomain(domain, region);
  if (!normalizedDomain) {
    return {error: 'El dominio público de Cognito Managed Login no es válido.'};
  }
  const location = browserWindow()?.location;
  if (!location?.origin) {
    return {error: 'No se pudo determinar el origen de retorno del sitio.'};
  }
  return {config: {
    domain: normalizedDomain,
    clientId,
    redirectUri: `${location.origin}/`,
    scopes: normalizeScopes(env.VITE_DATA_LENS_COGNITO_SCOPE),
  }};
}

export function configureCognitoConfigForTests(config?: CognitoAuthConfig): void {
  configOverride = config;
}

function bytesToBase64Url(bytes: Uint8Array): string {
  let binary = '';
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/g, '');
}

function randomUrlSafe(byteLength: number): string {
  const bytes = new Uint8Array(byteLength);
  crypto.getRandomValues(bytes);
  return bytesToBase64Url(bytes);
}

export async function pkceChallenge(verifier: string): Promise<string> {
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(verifier));
  return bytesToBase64Url(new Uint8Array(digest));
}

export function buildAuthorizationUrl(config: CognitoAuthConfig, state: string, codeChallenge: string): string {
  const url = new URL(`${config.domain}/oauth2/authorize`);
  url.searchParams.set('response_type', 'code');
  url.searchParams.set('client_id', config.clientId);
  url.searchParams.set('redirect_uri', config.redirectUri);
  url.searchParams.set('scope', config.scopes.join(' '));
  url.searchParams.set('state', state);
  url.searchParams.set('code_challenge', codeChallenge);
  url.searchParams.set('code_challenge_method', 'S256');
  return url.toString();
}

function transactionStorage(): Storage | undefined {
  try {
    return browserWindow()?.sessionStorage;
  } catch {
    return undefined;
  }
}

function saveTransaction(transaction: AuthTransaction): boolean {
  const storage = transactionStorage();
  if (!storage) return false;
  try {
    storage.setItem(TRANSACTION_KEY, JSON.stringify(transaction));
    return true;
  } catch {
    return false;
  }
}

function takeTransaction(): AuthTransaction | undefined {
  const storage = transactionStorage();
  if (!storage) return undefined;
  try {
    const raw = storage.getItem(TRANSACTION_KEY);
    storage.removeItem(TRANSACTION_KEY);
    if (!raw) return undefined;
    const parsed = JSON.parse(raw) as Partial<AuthTransaction>;
    if (!parsed || typeof parsed.state !== 'string' || typeof parsed.codeVerifier !== 'string'
      || typeof parsed.redirectUri !== 'string' || typeof parsed.createdAt !== 'number') return undefined;
    if (Date.now() - parsed.createdAt > TRANSACTION_TTL_MS) return undefined;
    return parsed as AuthTransaction;
  } catch {
    return undefined;
  }
}

function cleanCallbackUrl(config: CognitoAuthConfig): void {
  const win = browserWindow();
  if (!win?.history?.replaceState) return;
  try {
    const target = new URL(config.redirectUri);
    win.history.replaceState(null, '', target.pathname || '/');
  } catch {
    // Leaving the callback URL intact is safer than navigating away from the app.
  }
}

function base64UrlDecode(value: string): string {
  const normalized = value.replace(/-/g, '+').replace(/_/g, '/');
  const padded = normalized + '='.repeat((4 - normalized.length % 4) % 4);
  const binary = atob(padded);
  const bytes = Uint8Array.from(binary, char => char.charCodeAt(0));
  return new TextDecoder().decode(bytes);
}

export function decodeJwtClaims(token?: string | null): Record<string, unknown> | undefined {
  if (!token) return undefined;
  const segment = token.split('.')[1];
  if (!segment) return undefined;
  try {
    const parsed = JSON.parse(base64UrlDecode(segment));
    return parsed && typeof parsed === 'object' ? parsed as Record<string, unknown> : undefined;
  } catch {
    return undefined;
  }
}

export function parseTokenResponse(data: unknown, now = Date.now()): AuthSession {
  if (!data || typeof data !== 'object') throw new Error('Respuesta de inicio de sesión inválida.');
  const payload = data as Record<string, unknown>;
  const accessToken = typeof payload.access_token === 'string' ? payload.access_token : '';
  if (!accessToken || !/^[\x21-\x7E]+$/.test(accessToken) || accessToken.length > 16384) {
    throw new Error('Cognito no devolvió un token de acceso válido.');
  }
  const idToken = typeof payload.id_token === 'string' ? payload.id_token : undefined;
  const refreshToken = typeof payload.refresh_token === 'string' ? payload.refresh_token : undefined;
  let expiresAt = 0;
  const expiresIn = typeof payload.expires_in === 'number' ? payload.expires_in : Number(payload.expires_in);
  if (Number.isFinite(expiresIn) && expiresIn > 0) expiresAt = now + expiresIn * 1000;
  else {
    const exp = decodeJwtClaims(accessToken)?.exp;
    if (typeof exp === 'number' && Number.isFinite(exp)) expiresAt = exp * 1000;
  }
  if (!expiresAt || expiresAt <= now) throw new Error('La sesión recibida ya expiró.');
  const idClaims = decodeJwtClaims(idToken);
  const accessClaims = decodeJwtClaims(accessToken);
  const subjectValue = idClaims?.sub ?? accessClaims?.sub;
  const displayValue = idClaims?.email ?? idClaims?.preferred_username ?? idClaims?.username
    ?? accessClaims?.username ?? accessClaims?.['cognito:username'] ?? subjectValue;
  return {
    accessToken,
    idToken,
    refreshToken,
    expiresAt,
    subject: typeof subjectValue === 'string' ? subjectValue : undefined,
    displayName: typeof displayValue === 'string' ? displayValue : undefined,
  };
}

class InvalidGrant extends Error {}

async function requestTokens(config: CognitoAuthConfig, grant: Record<string, string>): Promise<AuthSession> {
  const body = new URLSearchParams({client_id: config.clientId, ...grant});
  let response: Response;
  try {
    response = await fetch(`${config.domain}/oauth2/token`, {
      method: 'POST',
      headers: {'Accept': 'application/json', 'Content-Type': 'application/x-www-form-urlencoded'},
      body,
      cache: 'no-store',
      redirect: 'error',
    });
  } catch {
    throw new Error('No se pudo contactar el servicio de inicio de sesión.');
  }
  let data: unknown;
  try {
    data = await response.json();
  } catch {
    data = undefined;
  }
  if (!response.ok) {
    const error = (data && typeof data === 'object' ? (data as Record<string, unknown>).error : undefined);
    if (error === 'invalid_grant') throw new InvalidGrant('El inicio de sesión expiró o no es válido. Intenta nuevamente.');
    throw new Error('No se pudo completar el inicio de sesión.');
  }
  return parseTokenResponse(data);
}

function setAuthenticated(next: AuthSession): void {
  session = next;
  sessionExpiredNotice = false;
  emit({status: 'authenticated', subject: next.subject, displayName: next.displayName, expiresAt: next.expiresAt});
}

export async function completeAuthorization(config: CognitoAuthConfig, locationHint?: Pick<Location, 'search' | 'href'>): Promise<boolean> {
  const win = browserWindow();
  const location = locationHint ?? win?.location;
  if (!location) return false;
  let search = location.search ?? '';
  if (!search && location.href) {
    try {
      search = new URL(location.href).search;
    } catch {
      search = '';
    }
  }
  const params = new URLSearchParams(search);
  const hasCallback = params.has('code') || params.has('state') || params.has('error');
  if (!hasCallback) return false;
  const transaction = takeTransaction();
  cleanCallbackUrl(config);
  if (params.has('error')) {
    const description = params.get('error_description');
    const message = description ? `Cognito rechazó el inicio de sesión: ${description}` : 'Cognito rechazó el inicio de sesión.';
    session = undefined;
    emit({status: 'error', error: message});
    return true;
  }
  const code = params.get('code') ?? '';
  const state = params.get('state') ?? '';
  if (!transaction || !state || !transaction.state || state !== transaction.state
    || transaction.redirectUri !== config.redirectUri) {
    session = undefined;
    emit({status: 'error', error: 'No se pudo validar el retorno de inicio de sesión. Vuelve a intentarlo.'});
    return true;
  }
  if (!code) {
    session = undefined;
    emit({status: 'error', error: 'El retorno de Cognito no incluyó un código de autorización.'});
    return true;
  }
  try {
    const next = await requestTokens(config, {grant_type: 'authorization_code', code,
      redirect_uri: config.redirectUri, code_verifier: transaction.codeVerifier});
    setAuthenticated(next);
  } catch (error) {
    session = undefined;
    emit({status: 'error', error: error instanceof Error ? error.message : 'No se pudo completar el inicio de sesión.'});
  }
  return true;
}

export async function initializeAuth(): Promise<void> {
  if (initialized) return initialization;
  initialization = (async () => {
    initialized = true;
    if (!isProductionDeployment()) {
      emit({status: 'anonymous'});
      return;
    }
    const result = getCognitoAuthConfig();
    if ('error' in result) {
      emit({status: 'error', error: result.error});
      return;
    }
    activeConfig = result.config;
    if (await completeAuthorization(result.config)) return;
    if (session && session.expiresAt > Date.now()) {
      setAuthenticated(session);
      return;
    }
    session = undefined;
    emit({status: sessionExpiredNotice ? 'expired' : 'anonymous', error: sessionExpiredNotice ? 'Tu sesión expiró. Inicia sesión nuevamente.' : undefined});
  })();
  return initialization;
}

export async function startLogin(): Promise<void> {
  if (!isProductionDeployment()) return;
  const result = getCognitoAuthConfig();
  if ('error' in result) {
    emit({status: 'error', error: result.error});
    return;
  }
  const config = result.config;
  activeConfig = config;
  const win = browserWindow();
  if (!win?.location) {
    emit({status: 'error', error: 'No se pudo iniciar el flujo de inicio de sesión en este navegador.'});
    return;
  }
  const state = randomUrlSafe(32);
  const codeVerifier = randomUrlSafe(64);
  const codeChallenge = await pkceChallenge(codeVerifier);
  if (!saveTransaction({state, codeVerifier, redirectUri: config.redirectUri, createdAt: Date.now()})) {
    emit({status: 'error', error: 'El navegador no permite conservar el estado temporal del inicio de sesión.'});
    return;
  }
  emit({status: 'authenticating', displayName: snapshot.displayName, subject: snapshot.subject});
  navigate(win.location, buildAuthorizationUrl(config, state, codeChallenge));
}

export function getAccessToken(now = Date.now()): string | null {
  return isProductionDeployment() && session && session.expiresAt > now ? session.accessToken : null;
}

export async function accessTokenForRequest(): Promise<string | null> {
  const current = session;
  const config = activeConfig ?? configOverride;
  const refreshToken = current?.refreshToken;
  if (!isProductionDeployment() || !current) return null;
  if (current.expiresAt > Date.now() + REFRESH_MARGIN_MS || !config || !refreshToken) {
    return getAccessToken();
  }
  if (pendingRefresh?.session === current) return pendingRefresh.token;
  const token = (async () => {
    try {
      const next = await requestTokens(config, {grant_type: 'refresh_token', refresh_token: refreshToken});
      if (session !== current) return null;
      setAuthenticated({...next, refreshToken: next.refreshToken ?? current.refreshToken,
        subject: next.subject ?? current.subject, displayName: next.displayName ?? current.displayName});
      return next.accessToken;
    } catch (error) {
      if (session !== current) return null;
      if (error instanceof InvalidGrant) return null;
      const validToken = getAccessToken();
      if (validToken) return validToken;
      throw error;
    } finally {
      if (pendingRefresh?.session === current) pendingRefresh = undefined;
    }
  })();
  pendingRefresh = {session: current, token};
  return token;
}

export function rejectAccessToken(authorization: string | undefined): void {
  if (session && authorization === `Bearer ${session.accessToken}`) {
    expireSession('Tu sesión expiró. Inicia sesión nuevamente.');
  }
}

export function expireSession(message = 'Tu sesión expiró o no es válida. Inicia sesión nuevamente.'): void {
  session = undefined;
  sessionExpiredNotice = true;
  if (snapshot.status !== 'error') emit({status: 'expired', error: message});
}

function navigate(location: Location, url: string): void {
  if (typeof location.assign === 'function') location.assign(url);
  else location.href = url;
}

export function logout(): void {
  session = undefined;
  sessionExpiredNotice = false;
  takeTransaction();
  emit({status: 'anonymous'});
  const win = browserWindow();
  const config = activeConfig ?? (configOverride ?? (() => {
    const result = getCognitoAuthConfig();
    return 'config' in result ? result.config : undefined;
  })());
  if (!win?.location || !config) return;
  try {
    const target = new URL(`${config.domain}/logout`);
    target.searchParams.set('client_id', config.clientId);
    target.searchParams.set('logout_uri', config.redirectUri);
    navigate(win.location, target.toString());
  } catch {
    // The in-memory session is already cleared; the app will show the sign-in screen.
  }
}

export function subscribeAuth(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function authSnapshot(): AuthSnapshot {
  return snapshot;
}

export function authHeader(): Record<string, string> {
  const token = getAccessToken();
  return token ? {Authorization: `Bearer ${token}`} : {};
}

export function setSessionForTests(next?: Partial<AuthSession>): void {
  if (!next) {
    session = undefined;
    return;
  }
  const accessToken = next.accessToken ?? 'fixture-access-token';
  const expiresAt = next.expiresAt ?? Date.now() + 60_000;
  session = {
    accessToken,
    idToken: next.idToken,
    refreshToken: next.refreshToken,
    expiresAt,
    subject: next.subject ?? 'fixture-subject',
    displayName: next.displayName ?? 'fixture@example.test',
  };
  emit({status: 'authenticated', subject: session.subject, displayName: session.displayName, expiresAt});
}

export function resetAuthForTests(): void {
  configOverride = undefined;
  activeConfig = undefined;
  pendingRefresh = undefined;
  session = undefined;
  snapshot = {status: 'initializing'};
  initialized = false;
  initialization = undefined;
  sessionExpiredNotice = false;
  listeners.clear();
}
