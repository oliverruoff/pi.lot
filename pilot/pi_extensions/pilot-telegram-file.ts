import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";
import { enqueue, localFile } from "./lib/outbox.js";

export default function (pi: ExtensionAPI) {
  pi.registerTool({
    name: "send_telegram_file",
    label: "Send Telegram File",
    description: "Send a local file from this pi.lot machine to the authorized Telegram chat. Use only when the user explicitly asks to receive a local file.",
    promptSnippet: "Send local files to the authorized Telegram chat",
    promptGuidelines: ["Use send_telegram_file only when the user explicitly asks to receive a local file via Telegram."],
    parameters: Type.Object({
      path: Type.String({ description: "Local file path to send" }),
      caption: Type.Optional(Type.String({ description: "Optional Telegram caption" })),
    }),
    async execute(_toolCallId, params, _signal, _onUpdate, ctx) {
      const filePath = await localFile(ctx.cwd, params.path);
      await enqueue({ path: filePath, caption: params.caption || "", session: ctx.sessionManager.getSessionFile() });
      return { content: [{ type: "text", text: `Queued ${filePath} to be sent via Telegram.` }] };
    },
  });
}
