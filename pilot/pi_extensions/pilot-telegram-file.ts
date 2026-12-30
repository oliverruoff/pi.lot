import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";
import { enqueue, localFile } from "./lib/outbox.js";

export default function (pi: ExtensionAPI) {
  const android = process.env.PILOT_ANDROID_ONLY === "1";
  const chat = android ? "pi.lot app" : "Telegram chat";
  pi.registerTool({
    name: android ? "send_app_file" : "send_telegram_file",
    label: android ? "Send App File" : "Send Telegram File",
    description: `Send a local file from this pi.lot machine to the authorized ${chat}. Use only when the user explicitly asks to receive a local file.`,
    promptSnippet: `Send local files to the authorized ${chat}`,
    promptGuidelines: ["Send files only when the user explicitly asks to receive them."],
    parameters: Type.Object({
      path: Type.String({ description: "Local file path to send" }),
      caption: Type.Optional(Type.String({ description: "Optional caption" })),
    }),
    async execute(_toolCallId, params, _signal, _onUpdate, ctx) {
      const filePath = await localFile(ctx.cwd, params.path);
      await enqueue({ path: filePath, caption: params.caption || "", session: ctx.sessionManager.getSessionFile() });
      return { content: [{ type: "text", text: `Queued ${filePath} for the ${chat}.` }] };
    },
  });
}
