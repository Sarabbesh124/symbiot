import { spawnSync } from "node:child_process";

const api = process.env.NEXT_PUBLIC_API_URL;
const project = process.env.CLOUDFLARE_PROJECT_NAME;
if (!api || !project) {
  console.error(
    "Set NEXT_PUBLIC_API_URL to the real HTTPS backend and CLOUDFLARE_PROJECT_NAME to your Pages project name. No deployment was attempted.",
  );
  process.exit(1);
}
const url = new URL(api);
if (
  url.protocol !== "https:" ||
  url.username ||
  url.password ||
  url.hostname === "localhost" ||
  url.hostname === "127.0.0.1" ||
  url.pathname !== "/" ||
  url.search ||
  url.hash
) {
  throw new Error(
    "Use a public HTTPS API origin without credentials, path or query.",
  );
}
const readiness = await fetch(`${url.origin}/ready`, {
  signal: AbortSignal.timeout(20000),
});
if (!readiness.ok)
  throw new Error(
    `Backend readiness failed (${readiness.status}); no deployment attempted.`,
  );
const npm = process.platform === "win32" ? "npm.cmd" : "npm";
function run(args) {
  // cmd.exe cannot safely represent arbitrary argument strings. These arguments
  // are fixed literals; the project name is separately restricted below.
  const result = spawnSync(npm, args, {
    stdio: "inherit",
    env: process.env,
    shell: process.platform === "win32",
  });
  if (result.error) throw result.error;
  if (result.status !== 0) process.exit(result.status ?? 1);
}
if (!/^[a-z0-9][a-z0-9-]{0,57}$/.test(project))
  throw new Error("Invalid Pages project name");
run(["run", "build"]);
run([
  "exec",
  "--yes",
  "--cache",
  ".npm-cache",
  "--package",
  "wrangler@4.177.0",
  "--",
  "wrangler",
  "pages",
  "deploy",
  "out",
  "--project-name",
  project,
]);
