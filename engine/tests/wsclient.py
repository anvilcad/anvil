"""Tiny JSON-RPC client for tests and examples."""
import asyncio, json, itertools

class Client:
    def __init__(self, url="ws://127.0.0.1:7878"):
        self.url = url; self.ids = itertools.count(1); self.notes = []
    async def __aenter__(self):
        import websockets
        self.ws = await websockets.connect(self.url, max_size=2**28); return self
    async def __aexit__(self, *a):
        await self.ws.close()
    async def call(self, method, **params):
        i = next(self.ids)
        await self.ws.send(json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params}))
        while True:
            m = json.loads(await self.ws.recv())
            if m.get("id") == i:
                if "error" in m: raise RuntimeError(json.dumps(m["error"]))
                return m["result"]
            self.notes.append(m)
    async def wait_note(self, method, pred=lambda p: True, timeout=600):
        async def w():
            while True:
                for k, n in enumerate(self.notes):
                    if n.get("method") == method and pred(n["params"]):
                        return self.notes.pop(k)["params"]
                self.notes.append(json.loads(await self.ws.recv()))
        return await asyncio.wait_for(w(), timeout)
