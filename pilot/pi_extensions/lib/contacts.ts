import { promises as fs } from "node:fs";

export async function contacts(): Promise<Record<string, { chat_id?: number }>> {
  const file = process.env.PILOT_TELEGRAM_CONTACTS;
  if (!file) throw new Error("PILOT_TELEGRAM_CONTACTS is not set");
  try {
    return JSON.parse(await fs.readFile(file, "utf8"));
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === "ENOENT") return {};
    throw error;
  }
}
