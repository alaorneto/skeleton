import assert from "node:assert/strict";
import test from "node:test";
import { modeAction, sourceLoader } from "../src/markdown-editor/mode.js";

test("a última escolha vale mesmo se o modo visual já estava montado", () => {
  assert.equal(modeAction("visual", "source", null), "wait");
  assert.equal(modeAction("visual", "visual", null), "keep");
  assert.equal(modeAction("visual", "visual", {}), "keep");
  assert.equal(modeAction("visual", "source", {}), "mount");
  assert.equal(modeAction(null, "visual", null), "mount");
});

test("pré-carga e clique compartilham o módulo e uma falha permite nova URL", async () => {
  const attempts = [];
  const load = sourceLoader(async attempt => {
    attempts.push(attempt);
    if (!attempt) throw Error("offline");
    return "editor";
  });
  const first = load();
  assert.equal(load(), first);
  await assert.rejects(first, /offline/);
  assert.equal(await load(), "editor");
  assert.equal(await load(), "editor");
  assert.deepEqual(attempts, [0, 1]);
});
