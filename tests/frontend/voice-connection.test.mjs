import assert from "node:assert/strict";
import test from "node:test";
import { voiceSessionOptions } from "../../public/assets/voice-connection.js";

test("public mode passes agentId and session context, not a signed URL", () => {
  const dynamicVariables = { secret__demo_capability: "test-capability" };
  assert.deepEqual(voiceSessionOptions({ connection_mode: "public", agent_id: "public-id", dynamic_variables: dynamicVariables }), {
    connectionType: "websocket", dynamicVariables, agentId: "public-id",
  });
});

test("private mode passes signedUrl without leaking API key or agentId", () => {
  const options = voiceSessionOptions({ connection_mode: "private", signed_url: "wss://api.elevenlabs.io/test", agent_id: "ignored", api_key: "never-pass" });
  assert.equal(options.signedUrl, "wss://api.elevenlabs.io/test");
  assert.equal("agentId" in options, false);
  assert.equal("api_key" in options, false);
});

test("a private connection never silently falls back to public", () => {
  assert.throws(() => voiceSessionOptions({ connection_mode: "private", agent_id: "public-id" }));
  assert.throws(() => voiceSessionOptions({ connection_mode: "public" }));
});
