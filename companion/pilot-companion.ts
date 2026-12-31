import { createConnection } from "node:net";
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";

// Keep the socket and the session binding local to this pi process.
async function request(ctx: ExtensionContext, action: string, params: object, signal?: AbortSignal) {
  const sessionFile = ctx.sessionManager.getSessionFile();
  const reply = await new Promise<string>((resolve) => {
    let response = "";
    const socket = createConnection("/tmp/pilot-live/browser.sock", () => {
      socket.write(JSON.stringify({ ...params, sessionFile, command: action }) + "\n");
    });
    const cancel = () => socket.destroy();
    signal?.addEventListener("abort", cancel, { once: true });
    socket.setEncoding("utf8");
    socket.setTimeout(190000, cancel);
    socket.on("data", (chunk) => { response += chunk; });
    socket.on("error", () => cancel());
    socket.on("close", () => {
      signal?.removeEventListener("abort", cancel);
      resolve(response.trim() || '{"ok":false,"error":"Companion unavailable. Respond in chat."}');
    });
  });
  return { content: [{ type: "text" as const, text: reply }], details: {} };
}

export default function (pi: ExtensionAPI) {
  const bind = (_: unknown, ctx: ExtensionContext) => {
    process.env.PILOT_SESSION_FILE = ctx.sessionManager.getSessionFile() || "";
  };
  pi.on("session_start", bind);
  pi.on("before_agent_start", bind);
  pi.registerTool({
    name: "render_ui",
    label: "Render in pi.lot",
    description: "Show a self-contained HTML or Markdown view in the current pi.lot session, inline or in a floating window. HTML can use local CSS and JS, no network, forms, storage, external resources or native bridge. Never collect credentials. Give a brief useful text summary in chat too.",
    parameters: Type.Object({
      title: Type.String({ maxLength: 80 }),
      format: Type.Union([Type.Literal("html"), Type.Literal("markdown")]),
      mode: Type.Union([Type.Literal("inline"), Type.Literal("window")]),
      content: Type.String({ maxLength: 65536 }),
    }),
    async execute(_id, args, signal, _update, ctx) { return request(ctx, "render_ui", args, signal); },
  });
  pi.registerTool({
    name: "login_vault",
    label: "pi.lot logins",
    description: "Look up accounts for the exact HTTPS sign-in origin without retrieving passwords. On the sign-in tab, browser-control request-login automatically uses one matching account. For multiple accounts, prompt the owner to choose. If none match, briefly explain why sign-in is needed and direct the owner to the secure pi.lot form before request-login. Never ask for or echo passwords in chat. Saving explicitly supplied credentials requires owner approval.",
    parameters: Type.Object({
      action: Type.Union([Type.Literal("lookup"), Type.Literal("save")]),
      origin: Type.String({ description: "Exact https://host[:port], no path" }),
      user: Type.Optional(Type.String()),
      password: Type.Optional(Type.String()),
    }),
    async execute(_id, args, signal, _update, ctx) { return request(ctx, "login_vault", args, signal); },
  });
}
