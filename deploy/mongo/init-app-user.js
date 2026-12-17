// Initializes a least-privilege application user restricted to the configured
// Data Lens database. Executed by the official mongo:7.0 entrypoint on first
// startup against an empty data directory.
const dbName = (process.env.DATA_LENS_MONGO_DATABASE || "data_lens").trim();
const rootUser = (process.env.MONGO_INITDB_ROOT_USERNAME || "").trim();
const appUser = (process.env.DATA_LENS_MONGO_APP_USER || "").trim();
const appPassword = process.env.DATA_LENS_MONGO_APP_PASSWORD || "";

if (!dbName || !appUser || !appPassword) {
  throw new Error(
    "DATA_LENS_MONGO_DATABASE, DATA_LENS_MONGO_APP_USER y DATA_LENS_MONGO_APP_PASSWORD son obligatorias."
  );
}
if (rootUser && appUser === rootUser) {
  throw new Error(
    "DATA_LENS_MONGO_APP_USER debe ser distinto de DATA_LENS_MONGO_ROOT_USER."
  );
}

const appDb = db.getSiblingDB(dbName);
const roleSpec = [{ role: "readWrite", db: dbName }];

if (appDb.getUser(appUser)) {
  appDb.updateUser(appUser, { pwd: appPassword, roles: roleSpec });
} else {
  appDb.createUser({ user: appUser, pwd: appPassword, roles: roleSpec });
}
