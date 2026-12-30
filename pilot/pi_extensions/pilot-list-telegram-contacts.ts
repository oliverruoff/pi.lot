import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";
import { contacts } from "./lib/contacts.js";

export default function (pi: ExtensionAPI) {
  if (process.env.PILOT_ANDROID_ONLY === "1") return;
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
}
