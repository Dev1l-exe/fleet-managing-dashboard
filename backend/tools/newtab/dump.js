#!/usr/bin/env node
/* Dump A New Homepage localStorage values from a Chrome Local Storage LevelDB. */
'use strict';

const { ClassicLevel } = require('classic-level');

const EXTENSION_ID = 'koccgpapcmnpikpnelhoiopakandghpc';
const KEY_PREFIX = Buffer.from(
  `_chrome-extension://${EXTENSION_ID}\x00\x01`,
  'latin1'
);

function decodeValue(raw) {
  const buf = Buffer.from(raw);
  if (buf.length === 0) return '';
  return buf[0] === 0
    ? buf.subarray(1).toString('utf16le')
    : buf.subarray(1).toString('utf8');
}

(async () => {
  const dbPath = process.argv[2];
  if (!dbPath) throw new Error('usage: node dump.js <leveldb-dir>');
  const db = new ClassicLevel(dbPath, {
    createIfMissing: false,
    keyEncoding: 'buffer',
    valueEncoding: 'buffer',
  });
  await db.open();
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
  await db.close();
  console.log(JSON.stringify(values));
})().catch((error) => {
  console.error(error && error.stack ? error.stack : String(error));
  process.exit(1);
});
