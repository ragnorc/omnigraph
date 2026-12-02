import asyncio, json, sys, time
# latency proxy: proxy.py LISTEN_PORT UPSTREAM_PORT RTT_MS STATS_FILE
lport, uport, rtt, stats_path = int(sys.argv[1]), int(sys.argv[2]), float(sys.argv[3]) / 1000.0, sys.argv[4]
BW = float(sys.argv[5]) * 1e6 if len(sys.argv) > 5 else 0  # bytes/s shared by all downstream traffic
SHARED = {'free': 0.0}
S = {"requests": {}, "bytes_up": 0, "bytes_down": 0, "connections": 0}
METHODS = (b"GET ", b"PUT ", b"HEAD ", b"POST ", b"DELETE ")
async def pump(r, w, one_way, up):
    q = asyncio.Queue()
    async def writer():
        while True:
            item = await q.get()
            if item is None:
                break
            due, data = item
            d = due - time.monotonic()
            if d > 0:
                await asyncio.sleep(d)
            w.write(data)
            await w.drain()
        try: w.close()
        except Exception: pass
    t = asyncio.create_task(writer())
    try:
        while True:
            data = await r.read(65536)
            if not data:
                break
            if up:
                S["bytes_up"] += len(data)
                for m in METHODS:
                    if data.startswith(m) and b" HTTP/1.1" in data[:2048]:
                        S["requests"][m.strip().decode()] = S["requests"].get(m.strip().decode(), 0) + 1
            else:
                S["bytes_down"] += len(data)
            due = time.monotonic() + one_way
            if BW and not up:
                due = max(due, SHARED['free'])
                SHARED['free'] = due + len(data) / BW
            q.put_nowait((due, data))
    except Exception:
        pass
    q.put_nowait(None)
    await t
async def handle(cr, cw):
    S["connections"] += 1
    ur, uw = await asyncio.open_connection("127.0.0.1", uport)
    await asyncio.gather(pump(cr, uw, rtt / 2, True), pump(ur, cw, rtt / 2, False))
async def dump():
    while True:
        json.dump(S, open(stats_path + ".tmp", "w")); 
        import os; os.replace(stats_path + ".tmp", stats_path)
        await asyncio.sleep(0.1)
async def main():
    srv = await asyncio.start_server(handle, "127.0.0.1", lport, backlog=512)
    await asyncio.gather(srv.serve_forever(), dump())
asyncio.run(main())
