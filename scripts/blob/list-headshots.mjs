// Write the file names of the headshots already in Vercel Blob to data/published-headshots.json,
// so the ingest asks the rugby site only for the ones we do not have.
import { list } from '@vercel/blob';
import { mkdir, writeFile } from 'node:fs/promises';

const PREFIX = 'urc/headshots/';
const names = [];
let cursor;
do {
  const page = await list({ prefix: PREFIX, cursor, limit: 1000 });
  names.push(...page.blobs.map((b) => b.pathname.slice(PREFIX.length)));
  cursor = page.hasMore ? page.cursor : undefined;
} while (cursor);

await mkdir(new URL('../../data/', import.meta.url), { recursive: true });
await writeFile(new URL('../../data/published-headshots.json', import.meta.url), JSON.stringify(names));
console.log(`${names.length} headshots already published`);
