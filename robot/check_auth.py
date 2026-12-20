"""Isolated checks using synthetic credentials, loopback ephemeral ports and no RUA client."""
import asyncio
import http.client
import json
import os
from pathlib import Path
import tempfile
import threading
from unittest.mock import AsyncMock, patch

os.environ.update(RUA_TARGET="sim", ARMCAM="off")
import controller_auth as auth
import panel
import service


async def main():
    with tempfile.TemporaryDirectory() as home:
        auth.ROOT = Path(home)/".clamp-control"
        auth.FILE = auth.ROOT/"credentials.json"
        auth.initialize()
        token = auth.credentials()["robot"]
        auth.FILE.chmod(0o644)
        try:
            auth.credentials()
        except PermissionError:
            pass
        else:
            raise AssertionError("public file accepted")
        auth.FILE.chmod(0o600)
        dispatch = AsyncMock(return_value=service.response(200, {"ok": True}))
        async def stub(method,path,body):
            if path == "/camera.jpg":
                return b"HTTP/1.1 200 OK\r\nContent-Length: 7\r\nContent-Type: image/jpeg\r\n\r\nfixture"
            return service.response(200, {"ok": True})
        dispatch.side_effect = stub
        server = await asyncio.start_server(service.handle,"127.0.0.1",0)
        port = server.sockets[0].getsockname()[1]
        panel.ROBOT = f"http://127.0.0.1:{port}"
        os.environ["ROBOT_PORT"] = str(port)
        with patch.object(service,"route",dispatch), panel.ThreadingHTTPServer(("127.0.0.1",0), panel.H) as ui:
            threading.Thread(target=ui.serve_forever,daemon=True).start()
            def checks():
                for path in ("/health","/camera.jpg","/task","/stop","/nudge","/home","/gesture","/look","/spots","/teach","/metrics"):
                    conn = http.client.HTTPConnection("127.0.0.1",port,timeout=2)
                    conn.request("GET" if path in ("/health","/camera.jpg","/spots","/metrics") else "POST",path)
                    reply=conn.getresponse()
                    assert reply.status==403 and not reply.getheader("Access-Control-Allow-Origin")
                    reply.read()
                    conn.close()
                for extra in [{"Origin":"http://127.0.0.1:3000"},{"Host":"invalid"},{"Authorization":"Bearer wrong"}]:
                    conn=http.client.HTTPConnection("127.0.0.1",port,timeout=2)
                    conn.request("GET","/health",headers={**auth.headers(),**extra})
                    assert conn.getresponse().status==403
                    conn.close()
                dispatch.assert_not_awaited()
                conn=http.client.HTTPConnection("127.0.0.1",port,timeout=2)
                conn.request("GET","/health",headers=auth.headers())
                reply=conn.getresponse()
                assert reply.status==200
                reply.read()
                first=conn.sock
                conn.request("GET","/health")
                assert first is conn.sock and conn.getresponse().status==403
                conn.close()
                hp=ui.server_port
                valid={"Authorization":auth.operator_header(),"Origin":f"http://127.0.0.1:{hp}"}
                for fields,status in [(valid,200),({**valid,"Origin":"https://other.invalid"},403),
                                      ({"Origin":valid["Origin"]},401),({"Authorization":valid["Authorization"]},403)]:
                    conn=http.client.HTTPConnection("127.0.0.1",hp,timeout=2)
                    conn.request("POST","/api/stop",body=b"{}",headers=fields)
                    r=conn.getresponse()
                    assert r.status==status,(r.status,status)
                    assert token.encode() not in r.read()
                    conn.close()
                assert dispatch.await_count==2
                conn=http.client.HTTPConnection("127.0.0.1",port,timeout=2)
                old=auth.headers()
                conn.request("GET","/health",headers=old)
                reply=conn.getresponse()
                assert reply.status==200
                reply.read()
                auth.FILE.unlink()  # test fixture only, inside TemporaryDirectory
                auth.initialize()
                conn.request("GET","/health",headers=old)
                assert conn.getresponse().status==403
                conn.close()
                assert dispatch.await_count==3
            async with server:
                try:
                    await asyncio.to_thread(checks)
                    env=dict(PATH=os.environ["PATH"],HOME=home,CLAMP_TEST_HOME=home,ROBOT_PORT=str(port),
                             ROBOT_URL=panel.ROBOT,BUDDY_SESSION_LOG="0")
                    proc=await asyncio.create_subprocess_exec("node","app/scripts/controller-auth-test.mjs",env=env,
                        cwd=Path(__file__).resolve().parents[1])
                    assert await asyncio.wait_for(proc.wait(),20)==0
                finally:
                    await asyncio.to_thread(ui.shutdown)
        print("Controller and panel checks passed")


if __name__=="__main__":
    asyncio.run(main())
