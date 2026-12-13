import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";
import { randomUUID } from "node:crypto";
import { promises as fs } from "node:fs";
import path from "node:path";

async function contacts(): Promise<Record<string, { chat_id?: number }>> {
  const file = process.env.PILOT_TELEGRAM_CONTACTS;
  if (!file) throw new Error("PILOT_TELEGRAM_CONTACTS is not set");
  try {
    return JSON.parse(await fs.readFile(file, "utf8"));
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === "ENOENT") return {};
    throw error;
  }
}

export default function (pi: ExtensionAPI) {
  pi.registerTool({
    name: "list_telegram_contacts",
    label: "List Telegram Contacts",
    description: "List registered Telegram recipients by name. Only the main user can invite recipients with /adduser <name>.",
    parameters: Type.Object({}),
    async execute() {
      const names = Object.entries(await contacts())
        .filter(([, entry]) => entry.chat_id !== undefined)
        .map(([name]) => name);
      return { content: [{ type: "text", text: JSON.stringify(names) }] };
    },
  });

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
      const file = params.path ? path.resolve(ctx.cwd, params.path) : undefined;
      if (file && !(await fs.stat(file)).isFile()) throw new Error(`${file} is not a file`);
      if (file && (params.text?.length ?? 0) > 1024) throw new Error("File captions cannot exceed 1024 characters");
      const outbox = process.env.PILOT_TELEGRAM_FILE_OUTBOX;
      if (!outbox) throw new Error("PILOT_TELEGRAM_FILE_OUTBOX is not set");
      const chatId = (await contacts())[params.recipient]?.chat_id;
      if (chatId === undefined) throw new Error(`Contact is not registered: ${params.recipient}`);
      await fs.mkdir(outbox, { recursive: true });
      const id = `${Date.now()}-${randomUUID()}`;
      const temporary = path.join(outbox, `${id}.tmp`);
      await fs.writeFile(temporary, JSON.stringify({ recipient: params.recipient, chat_id: chatId, ...(file ? { path: file, caption: params.text } : { text: params.text }) }) + "\n", "utf8");
      await fs.rename(temporary, path.join(outbox, `${id}.json`));
      return { content: [{ type: "text", text: `Message to ${params.recipient} queued for Telegram delivery.` }] };
    },
  });
}
