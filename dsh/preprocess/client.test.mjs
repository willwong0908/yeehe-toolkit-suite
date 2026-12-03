import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import test from "node:test";
import {runInNewContext} from "node:vm";

// DSH bindings expose the public SessionFace. Access to the binding owner's
// injected Cordis context is intentionally unavailable to our plugin.
function panelServices(promptResult = {ok:true, value:{accepted:true}}) {
  let plugin, api;
  const calls = [];
  const scope = {EventTarget,CustomEvent,window:{__ModuleLoader__:{load:entry => { plugin = entry.factory(() => ({})); }}}};
  runInNewContext(readFileSync(new URL("./client.mjs", import.meta.url), "utf8"), scope);
  const services = {
    slots:{
      inject:(_name, install) => install(),
      register(options) { if (options.name === "main") api = options.inject().api; },
    },
    sessions:{
      list:{getSnapshot:() => ({}), subscribe:() => () => {}},
      using:async (id, options, fn) => {
        calls.push(["retain", id, options.source]);
        return fn({ready:Promise.resolve({
          get ctx() { throw Error("Wrong Cordis context"); },
          session:{prompt:async (parts, mode) => {
            calls.push(["prompt", structuredClone(parts), mode]);
            return promptResult;
          }},
        })});
      },
    },
    uiWorkspace:{
      openSession:id => calls.push(["open",id]),
      pickDirectory:async () => "D:/project",
      connectWorkspace:async id => "session-" + id,
    },
    layout:{selectPanel:id=>calls.push(["panel",id])},
    remote:{workspaceFiles:{search:async () => ({ok:true,value:{matches:[]}})}},
    connection:{rpc:{call:async (_channel, _endpoint, payload) => ({ok:true,value:payload.sessionId})}},
  };
  plugin.apply(new Proxy(services,{get(target, key) {
    assert.ok(plugin.inject.includes(key), "Undeclared root service " + String(key));
    return target[key];
  }}));
  return {api, calls};
}

test("project controls only consume declared root services", async () => {
  const {api,calls} = panelServices();
  api.openProjects();
  assert.deepEqual(calls,[["panel","yeehe-preprocess-workbench"]]);
  assert.equal(await api.call("project", "status", {}), "project");
  assert.equal(await api.call("project", "inspect_source", {includeHeaders:false}), "project");
});

test("agent handoff uses the retained session face and waits for prompt admission", async () => {
  const {api,calls} = panelServices();
  await api.handoff("project-A", "fixture-task", () => true);
  assert.deepEqual(calls[0], ["retain","project-A","controllerOperation"]);
  const [operation,parts,mode] = calls[1];
  assert.equal(operation, "prompt");
  assert.equal(mode, "queue");
  assert.equal(parts[0].type, "text");
  assert.match(parts[0].text, /yeehe-preprocess.*fixture-task/);
  assert.deepEqual(calls[2], ["open","project-A"]);
});

test("refused submissions leave the panel in place; stale navigations stay closed", async () => {
  const refused = panelServices({ok:false,error:{code:"denied",message:"会话不可用"}});
  await assert.rejects(refused.api.handoff("project-A","test",() => true), /会话不可用/);
  assert.equal(refused.calls.length, 2);
  const stale = panelServices();
  await stale.api.handoff("project-B","other",() => false);
  assert.equal(stale.calls.length, 2);
});
