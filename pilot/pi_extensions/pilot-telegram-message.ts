import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";
import { contacts } from "./lib/contacts.js";
import { enqueue, localFile } from "./lib/outbox.js";

export default function (pi: ExtensionAPI) {
  if (process.env.PILOT_ANDROID_ONLY === "1") return;
  pi.registerTool({
    name: "send_telegram_message",
    label: "Send Telegram Message",
    description: "Queue text or a local file with optional caption to a registered Telegram recipient. Only send content and files explicitly requested by the main user, including scheduled messages. Queued does not mean delivered; delivery errors are reported to the main user.",
    parameters: Type.Object({
      recipient: Type.String({ description: "Exact name from list_telegram_contacts" }),
      text: Type.Optional(Type.String({ minLength: 1, maxLength: 4096, description: "Message or file caption (max 1024 characters)" })),
      path: Type.Optional(Type.String({ minLength: 1, description: "Local file to attach" })),
    }),
    async execute(_toolCallId, params, _signal, _onUpdate, ctx) {
      if (!params.path && !params.text) throw new Error("Provide text or a file path");
      const file = params.path ? await localFile(ctx.cwd, params.path) : undefined;
      if (file && (params.text?.length ?? 0) > 1024) throw new Error("File captions cannot exceed 1024 characters");
      const chatId = (await contacts())[params.recipient]?.chat_id;
      if (chatId === undefined) throw new Error(`Contact is not registered: ${params.recipient}`);
      const target = { recipient: params.recipient, chat_id: chatId };
      if (file) await enqueue({ ...target, path: file, caption: params.text });
      else await enqueue({ ...target, text: params.text! });
      return { content: [{ type: "text", text: `Message to ${params.recipient} queued for Telegram delivery.` }] };
    },
  });
}
