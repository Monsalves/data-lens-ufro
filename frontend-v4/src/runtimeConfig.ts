export interface ViteRuntimeEnv {
  MODE?: string;
  VITE_DATA_LENS_MODE?: string;
  VITE_DATA_LENS_COGNITO_DOMAIN?: string;
  VITE_DATA_LENS_COGNITO_CLIENT_ID?: string;
  VITE_DATA_LENS_COGNITO_USER_POOL_ID?: string;
  VITE_DATA_LENS_COGNITO_REGION?: string;
  VITE_DATA_LENS_COGNITO_SCOPE?: string;
}

let productionOverride: boolean | undefined;

function processEnvironment(): ViteRuntimeEnv {
  const env = (globalThis as {process?: {env?: Record<string, string | undefined>}}).process?.env;
  if (!env) return {};
  return {
    MODE: env.MODE,
    VITE_DATA_LENS_MODE: env.VITE_DATA_LENS_MODE,
    VITE_DATA_LENS_COGNITO_DOMAIN: env.VITE_DATA_LENS_COGNITO_DOMAIN,
    VITE_DATA_LENS_COGNITO_CLIENT_ID: env.VITE_DATA_LENS_COGNITO_CLIENT_ID,
    VITE_DATA_LENS_COGNITO_USER_POOL_ID: env.VITE_DATA_LENS_COGNITO_USER_POOL_ID,
    VITE_DATA_LENS_COGNITO_REGION: env.VITE_DATA_LENS_COGNITO_REGION,
    VITE_DATA_LENS_COGNITO_SCOPE: env.VITE_DATA_LENS_COGNITO_SCOPE,
  };
}

export function runtimeEnvironment(): ViteRuntimeEnv {
  // Vite replaces import.meta.env at build time; the process fallback keeps the
  // public deployment flags testable from plain Node without loading .env files.
  return (import.meta as {env?: ViteRuntimeEnv}).env ?? processEnvironment();
}

// Explicit deployment flag. A normal `vite build` is also NODE_ENV=production,
// so MODE/PROD alone must not activate the production authentication UI.
export function isProductionDeployment(): boolean {
  if (productionOverride !== undefined) return productionOverride;
  const env = runtimeEnvironment();
  return env.MODE !== 'visual' && env.VITE_DATA_LENS_MODE === 'production';
}

export function setProductionDeploymentForTests(value?: boolean): void {
  productionOverride = value;
}
