import './host.js';
await import('./runtime/pyodide.js');
const originalPut = IDBObjectStore.prototype.put;
const originalIndexedDB = indexedDB;
window.chuggTestControls = {
  reset() {
    return new Promise((resolve, reject) => {
      const request = indexedDB.deleteDatabase('chugg');
      request.onsuccess = () => resolve(); request.onerror = () => reject(request.error);
    });
  },
  failWrites(enabled) {
    IDBObjectStore.prototype.put = enabled ? function(...args) {
      if (this.name === 'settings') throw new DOMException('Storage full', 'QuotaExceededError');
      return originalPut.apply(this, args);
    } : originalPut;
  },
  // A database exactly as version 1 builds left it: records without a schedule, plus the
  // retired per-side draw tally.
  seedVersion1(records, settings) {
    return new Promise((resolve, reject) => {
      const request = indexedDB.open('chugg', 1);
      request.onupgradeneeded = () => {
        request.result.createObjectStore('progress', {keyPath: ['lineId', 'side']});
        request.result.createObjectStore('settings');
      };
      request.onerror = () => reject(request.error);
      request.onsuccess = () => {
        const db = request.result;
        const tx = db.transaction(['progress', 'settings'], 'readwrite');
        for (const row of JSON.parse(records)) tx.objectStore('progress').put(row);
        for (const [key, value] of Object.entries(JSON.parse(settings))) tx.objectStore('settings').put(value, key);
        tx.oncomplete = () => { db.close(); resolve(); };
        tx.onabort = () => { db.close(); reject(tx.error); };
      };
    });
  },
  // What IndexedDB holds right now, bypassing the repository.
  raw() {
    return new Promise((resolve, reject) => {
      const request = indexedDB.open('chugg');
      request.onerror = () => reject(request.error);
      request.onsuccess = () => {
        const db = request.result;
        const tx = db.transaction(['progress', 'settings'], 'readonly');
        const rows = tx.objectStore('progress').getAll();
        const keys = tx.objectStore('settings').getAllKeys();
        tx.oncomplete = () => {
          db.close();
          resolve(JSON.stringify({version: db.version, progress: rows.result, settings: keys.result}));
        };
      };
    });
  },
  unavailable(enabled) { Object.defineProperty(window, 'indexedDB', {configurable: true, value: enabled ? undefined : originalIndexedDB}); }
};
try {
  const runtime = await loadPyodide({indexURL: new URL('./runtime/', import.meta.url).href});
  const response = await fetch('./app.zip');
  runtime.unpackArchive(await response.arrayBuffer(), 'zip', {extractDir:'/app'});
  const result = await runtime.runPythonAsync(`
import sys
sys.path.insert(0, '/app')
from js import chuggHost, chuggTestControls
from pyodide.ffi import create_proxy
from chugg.storage import Repository
from browser_contract import run
await run(Repository(chuggHost, create_proxy), chuggTestControls)
`);
  document.querySelector('h1').textContent = 'Browser contracts passed';
  for (const check of JSON.parse(result)) {
    const item = document.createElement('li'); item.textContent = check; document.querySelector('ol').append(item);
  }
} catch (error) {
  document.querySelector('h1').textContent = 'Browser contracts failed';
  document.querySelector('pre').textContent = String(error);
  console.error(error);
}
