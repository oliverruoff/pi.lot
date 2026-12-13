import { randomUUID } from "node:crypto";
import { promises as fs } from "node:fs";
import path from "node:path";

type Delivery =
  | { path: string; caption: string; session?: string }
  | { recipient: string; chat_id: number; text: string }
  | { recipient: string; chat_id: number; path: string; caption?: string };

export async function localFile(cwd: string, name: string) {
  const file = path.resolve(cwd, name);
  if (!(await fs.stat(file)).isFile()) throw new Error(`${file} is not a file`);
  return file;
}

export async function enqueue(delivery: Delivery) {
  const outbox = process.env.PILOT_TELEGRAM_FILE_OUTBOX;
  if (!outbox) throw new Error("PILOT_TELEGRAM_FILE_OUTBOX is not set");
  await fs.mkdir(outbox, { recursive: true });
  const base = path.join(outbox, `${Date.now()}-${randomUUID()}`);
  // The Python watcher must never see a partially written JSON file.
  await fs.writeFile(`${base}.tmp`, JSON.stringify(delivery) + "\n", "utf8");
  await fs.rename(`${base}.tmp`, `${base}.json`);
}
