#!/usr/bin/env node
/*
 * Merge A New Homepage settings into a copied Chrome Local Storage LevelDB.
 *
 * Usage: node merge.js <leveldb-dir> <newtab-settings.json>
 *
 * The extension stores its state in localStorage, not chrome.storage, so the
 * only reliable way to seed it is to write the Local Storage records directly.
 * This script is always run against a copy of the station profile; the original
 * is backed up on the station before the merged copy is swapped in.
 */
'use strict';

const fs = require('fs');
const { ClassicLevel } = require('classic-level');

const EXTENSION_ID = 'koccgpapcmnpikpnelhoiopakandghpc';
const KEY_PREFIX = Buffer.from(
  `_chrome-extension://${EXTENSION_ID}\x00\x01`,
  'latin1'
);

function decodeValue(raw) {
  const buf = Buffer.from(raw);
  if (buf.length === 0) return '';
  // Chromium stores a one-byte encoding marker: 0 = UTF-16LE, 1 = UTF-8.
  return buf[0] === 0
    ? buf.subarray(1).toString('utf16le')
    : buf.subarray(1).toString('utf8');
}

async function readExtensionValues(db) {
  const values = {};
  for await (const [key, value] of db.iterator()) {
    const buf = Buffer.from(key);
    if (
      buf.length > KEY_PREFIX.length &&
      buf.subarray(0, KEY_PREFIX.length).equals(KEY_PREFIX)
    ) {
      values[buf.subarray(KEY_PREFIX.length).toString('latin1')] = decodeValue(value);
    }
  }
  return values;
}

(async () => {
  const dbPath = process.argv[2];
  const settingsPath = process.argv[3];
  if (!dbPath || !settingsPath) {
    throw new Error('usage: node merge.js <leveldb-dir> <newtab-settings.json>');
  }

  const doc = JSON.parse(fs.readFileSync(settingsPath, 'utf8'));
  const values = doc.values || doc;
  if (!values || typeof values !== 'object' || Array.isArray(values)) {
    throw new Error('settings file has no values object');
  }

  const db = new ClassicLevel(dbPath, {
    createIfMissing: false,
    keyEncoding: 'buffer',
    valueEncoding: 'buffer',
  });
  await db.open();

  const before = await readExtensionValues(db);

  for (const [name, text] of Object.entries(values)) {
    const key = Buffer.concat([KEY_PREFIX, Buffer.from(name, 'latin1')]);
    const value = Buffer.concat([
      Buffer.from([1]),
      Buffer.from(String(text), 'utf8'),
    ]);
    await db.put(key, value);
  }

  const after = await readExtensionValues(db);
  await db.close();

  const mismatches = Object.keys(values).filter(
    (name) => after[name] !== String(values[name])
  );
  const result = {
    ok: mismatches.length === 0,
    updated_keys: Object.keys(values),
    existing_key_count: Object.keys(before).length,
    final_key_count: Object.keys(after).length,
    mismatches,
  };
  console.log(JSON.stringify(result));
  if (!result.ok) process.exit(2);
})().catch((error) => {
  console.error(error && error.stack ? error.stack : String(error));
  process.exit(1);
});
