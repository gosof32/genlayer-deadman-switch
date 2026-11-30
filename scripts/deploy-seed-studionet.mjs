// Deploy Dead Man's Switch to GenLayer Studionet and seed one demo switch.
//
//   npm install
//   DRY_RUN=1 node scripts/deploy-seed-studionet.mjs                 # print the plan, touch nothing
//   node scripts/deploy-seed-studionet.mjs                           # deploy + seed a demo switch
//   CHECK=1 node scripts/deploy-seed-studionet.mjs                  # also run check(<switch id>) once
//   CONTRACT=0x... node scripts/deploy-seed-studionet.mjs           # use an existing deployment
//
// Demo switch: BENEFICIARY (default: the deployer), SOURCE_URL (default: the deployer's
// public GitHub Atom feed), SOURCE_KIND=atom, INACTIVITY_DAYS=30, DEPOSIT_GEN=0.000001.
// The deposit is deliberately dust: the throwaway signer is funded by Studionet's
// sim_fundAccount faucet call only. For a real deposit, run with PRIVATE_KEY set to an
// account that holds test GEN (e.g. your GenLayer Studio wallet) and a larger DEPOSIT_GEN.
//
// Constructor: none (limits are constants in the contract).
// Signer: PRIVATE_KEY if set, otherwise a throwaway key in the git-ignored artifacts/keys.json,
// funded with Studionet's sim_fundAccount faucet call. State goes to deployments/studionet.json.

import fs from "node:fs";

const DRY = !!process.env.DRY_RUN;
const DO_CHECK = process.env.CHECK === "1";
const BENEFICIARY = (process.env.BENEFICIARY || "").trim();
const SOURCE_URL = (process.env.SOURCE_URL || "https://github.com/gosof32.atom").trim();
const SOURCE_KIND = (process.env.SOURCE_KIND || "atom").trim().toLowerCase();
const INACTIVITY_DAYS = Number(process.env.INACTIVITY_DAYS || 30);
const DEPOSIT_GEN = process.env.DEPOSIT_GEN || "0.000001";
const KEYS = new URL("../artifacts/keys.json", import.meta.url);
const OUT = new URL("../deployments/studionet.json", import.meta.url);
const CODE = new URL("../contracts/deadman_switch.py", import.meta.url);

const depositWei = (gen) => {
  const [whole = "0", frac = ""] = String(gen).split(".");
  return BigInt(whole + frac.padEnd(18, "0").slice(0, 18));
};

if (DRY) {
  console.log("DRY RUN: no network calls, no transactions, no signing.\n");
  console.log(`1. deploy contracts/deadman_switch.py (${fs.statSync(CODE).size} bytes)`);
  console.log("   constructor args: none");
  console.log(`2. create_switch(beneficiary=${BENEFICIARY || "<deployer>"}, source_url=${SOURCE_URL}, source_kind=${SOURCE_KIND}, inactivity_days=${INACTIVITY_DAYS}) with value ${DEPOSIT_GEN} GEN`);
  console.log("3. after the switch triggers (or with CHECK=1): check(<switch id>), then release(<switch id>) pays the beneficiary");
  process.exit(0);
}

const { createClient, createAccount, generatePrivateKey } = await import("genlayer-js");
const { studionet } = await import("genlayer-js/chains");
const client = createClient({ chain: studionet });
const json = (v) => JSON.parse(JSON.stringify(v, (_, x) => (typeof x === "bigint" ? x.toString() : x instanceof Map ? Object.fromEntries(x) : x)));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const state = fs.existsSync(OUT) ? JSON.parse(fs.readFileSync(OUT, "utf8")) : { transactions: [] };

function save(extra = {}) {
  fs.mkdirSync(new URL("../deployments/", import.meta.url), { recursive: true });
  Object.assign(state, extra, { network: "studionet", rpc: "https://studio.genlayer.com/api", updated_at: new Date().toISOString() });
  fs.writeFileSync(OUT, JSON.stringify(json(state), null, 2) + "\n");
}

async function retry(fn, tries = 6) {
  for (let i = 1; ; i++) {
    try { return await fn(); } catch (e) { if (i >= tries) throw e; await sleep(3000 * i); }
  }
}

async function waitFinal(hash) {
  for (;;) {
    const tx = await retry(() => client.getTransaction({ hash }));
    const name = tx?.statusName ?? tx?.status_name ?? tx?.status;
    if (["FINALIZED", "CANCELED", "UNDETERMINED", "LEADER_TIMEOUT", "VALIDATORS_TIMEOUT"].includes(name)) return json(tx);
    await sleep(5000);
  }
}

function leaderReturn(tx) {
  const leader = tx.consensus_data?.leader_receipt?.[0] ?? tx.consensus_data?.leader_receipt ?? {};
  return leader.result?.payload?.readable ?? leader.result?.payload ?? null;
}

async function send(label, fn) {
  process.stdout.write(`- ${label} ... `);
  const hash = await retry(fn);
  state.transactions.push({ label, hash, submitted_at: new Date().toISOString() });
  save();
  const tx = await waitFinal(hash);
  const rec = state.transactions[state.transactions.length - 1];
  Object.assign(rec, { status: tx.statusName ?? tx.status_name ?? tx.status, returnValue: leaderReturn(tx) });
  save();
  console.log(`${rec.status} ${JSON.stringify(rec.returnValue ?? "").slice(0, 400)}`);
  return { tx, rec };
}

async function main() {
  let key = process.env.PRIVATE_KEY;
  if (!key) {
    if (!fs.existsSync(KEYS)) {
      fs.mkdirSync(new URL("../artifacts/", import.meta.url), { recursive: true });
      fs.writeFileSync(KEYS, JSON.stringify({ deployer: generatePrivateKey() }, null, 2));
    }
    key = JSON.parse(fs.readFileSync(KEYS, "utf8")).deployer;
  }
  const account = createAccount(key);
  if (!state.account) {
    if (!process.env.PRIVATE_KEY) await retry(() => client.request({ method: "sim_fundAccount", params: [account.address, 10_000_000_000_000] }));
    save({ account: account.address });
  }
  if (process.env.CONTRACT) save({ contract: process.env.CONTRACT });
  if (!state.contract) {
    const code = fs.readFileSync(CODE, "utf8");
    const { tx } = await send("deploy", () => client.deployContract({ account, code, args: [] }));
    const address = tx.data?.contract_address ?? tx.recipient ?? tx.to_address ?? tx.txDataDecoded?.contractAddress;
    if (!address) throw new Error("no contract address in the deploy receipt");
    save({ contract: address, constructor_args: [] });
    console.log(`  contract: ${address}`);
  }
  const C = state.contract;
  const beneficiary = BENEFICIARY || account.address;
  const write = (functionName, args, value = 0n) => () => client.writeContract({ account, address: C, functionName, args, value });
  const read = (functionName, args) => retry(() => client.readContract({ address: C, functionName, args }));

  if (!state.switch) {
    const { rec } = await send(
      `create_switch(beneficiary=${beneficiary}, ${SOURCE_URL}, ${SOURCE_KIND}, ${INACTIVITY_DAYS} days, ${DEPOSIT_GEN} GEN)`,
      write("create_switch", [beneficiary, SOURCE_URL, SOURCE_KIND, INACTIVITY_DAYS], depositWei(DEPOSIT_GEN)),
    );
    const sid = Number(rec.returnValue);
    if (!sid) throw new Error("no switch id in the create_switch return value");
    save({ switch: { id: sid, owner: account.address, beneficiary, source_url: SOURCE_URL, source_kind: SOURCE_KIND, inactivity_days: INACTIVITY_DAYS, deposit_gen: DEPOSIT_GEN } });
    console.log(`\nDemo switch #${sid} created. It arms on ${SOURCE_URL} (${SOURCE_KIND}).`);
    console.log(`  ping(${sid}) any time to prove the owner is alive; cancel(${sid}) refunds the deposit.`);
  }
  if (DO_CHECK) {
    await send(`check(${state.switch.id})`, write("check", [state.switch.id]));
    save({ final_state: { switch: json(await read("get_switch", [state.switch.id])), stats: json(await read("get_stats", [])) } });
    console.log(JSON.stringify(state.final_state, null, 2));
  }
}

main().catch((e) => { save(); console.error(e); process.exit(1); });
