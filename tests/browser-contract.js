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
  // A database as version 1 builds left it: a record without a schedule, and a draw tally.
  legacy() {
    return new Promise((resolve, reject) => {
      const request = indexedDB.open('chugg', 1);
      request.onupgradeneeded = () => {
        const db = request.result;
        db.createObjectStore('progress', {keyPath: ['lineId', 'side']}).put({lineId: 'italian-main', side: 'w', completions: 1, cleanCompletions: 0, lastCompletedAt: 1700000000000, lastMistakes: 1, lastHints: 0});
        db.createObjectStore('settings').put({'italian-main:w': 2}, 'sampled');
      };
      request.onsuccess = () => { request.result.close(); resolve(); };
      request.onerror = () => reject(request.error);
    });
  },
  setting(key) {
    return new Promise((resolve, reject) => {
      const request = indexedDB.open('chugg');
      request.onsuccess = () => {
        const db = request.result;
        const read = db.transaction('settings').objectStore('settings').get(key);
        read.onsuccess = () => { db.close(); resolve(JSON.stringify(read.result ?? null)); };
        read.onerror = () => { db.close(); reject(read.error); };
      };
      request.onerror = () => reject(request.error);
    });
  },
  failWrites(enabled) {
    IDBObjectStore.prototype.put = enabled ? function(...args) {
      if (this.name === 'settings') throw new DOMException('Storage full', 'QuotaExceededError');
      return originalPut.apply(this, args);
    } : originalPut;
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
