// Only ephemeral browser credentials are accepted; the server API key never reaches this module.
export function voiceSessionOptions(connection) {
  const options = {
    connectionType: "websocket",
    dynamicVariables: connection.dynamic_variables,
  };
  if (connection.connection_mode === "public" && connection.agent_id) {
    return { ...options, agentId: connection.agent_id };
  }
  if (connection.connection_mode === "private" && connection.signed_url) {
    return { ...options, signedUrl: connection.signed_url };
  }
  throw new Error("Не удалось получить параметры подключения к агенту");
}
