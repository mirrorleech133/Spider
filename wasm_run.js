const fs = require('fs');
const wasmPath = process.argv[2];
const signedUrl = process.argv[3];
const bytes = fs.readFileSync(wasmPath);
const enc = new TextEncoder(), dec = new TextDecoder('utf-8');
let X = null;
const impl = {
    __wbindgen_malloc: (size, align) => X.__wbindgen_malloc(size, align || 1),
    __wbindgen_realloc: (ptr, old, align, nw) => X.__wbindgen_realloc(ptr, old, align, nw),
    __wbindgen_free: () => {},
    __wbindgen_string_new: (ptr, len) => dec.decode(new Uint8Array(X.memory.buffer, ptr >>> 0, len)),
    __wbindgen_string_get: (retptr, val) => {
        const b = enc.encode(typeof val === 'string' ? val : '');
        const ptr = X.__wbindgen_malloc(b.length, 1);
        new Uint8Array(X.memory.buffer).set(b, ptr >>> 0);
        const i32 = new Int32Array(X.memory.buffer);
        i32[(retptr >>> 2)] = ptr >>> 0;
        i32[(retptr >>> 2) + 1] = b.length;
    },
    __wbindgen_exn_store: () => {},
    __wbindgen_throw: (ptr, len) => { throw new Error(dec.decode(new Uint8Array(X.memory.buffer, ptr >>> 0, len))); },
    __externref_table_alloc: () => X.__externref_table_alloc(),
    __externref_table_dealloc: (i) => X.__externref_table_dealloc(i),
    __wbindgen_start: () => {},
};
const wbg = new Proxy(impl, { get: (t, name) => (name in t) ? t[name] : ((...a) => 0) });
(async () => {
    try {
        const { instance } = await WebAssembly.instantiate(bytes, { wbg });
        X = instance.exports;
        if (X.__wbindgen_start) X.__wbindgen_start();
        if (X.init_wasm) { try { X.init_wasm(); } catch (e) {} }
        for (let i = 0; i < 60; i++) {
            try { if (X.is_initialized && X.is_initialized()) break; } catch (e) {}
            await new Promise(r => setTimeout(r, 50));
        }
        const result = X.deobfuscate(signedUrl, null);
        console.log(typeof result === 'string' ? result : JSON.stringify(result));
    } catch (e) {
        console.error(JSON.stringify({ error: e.message }));
        process.exit(1);
    }
})();
