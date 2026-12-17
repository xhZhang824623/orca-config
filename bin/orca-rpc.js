// Call one method on the local Orca runtime, using the client of the Orca CLI that is running now.
// Usage: orca-rpc <method> [json-params]   (via the bin/orca-rpc wrapper, which finds the runtime)
const [root, method, params] = process.argv.slice(2);
const { RuntimeClient } = require(root + '/resources/app.asar.unpacked/out/cli/runtime/client.js');
(async () => {
  const client = new RuntimeClient(undefined, undefined, null, null);
  const res = params ? await client.call(method, JSON.parse(params)) : await client.call(method);
  process.stdout.write(JSON.stringify(res));
  process.exit(0);
})().catch(e => { console.error(String((e && e.message) || e)); process.exit(1); });
