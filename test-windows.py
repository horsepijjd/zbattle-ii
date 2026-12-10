"""Exercise directory joins, cartridge admission and direct transfers with Windows clients."""
import argparse
from pathlib import Path
import ctypes
from ctypes import wintypes
from contextlib import ExitStack
import importlib.util
import json
import os
import shutil
import socket
import subprocess
import tempfile
import time
from urllib.request import urlopen
from test_support import directory_binary

here=Path(__file__).resolve().parent
base=Path(os.environ.get("ZLINKER_RS_DIR",here.parent/"zlinker-rs"))
spec=importlib.util.spec_from_file_location("selector",str(base/"test-selector.py"))
gui=importlib.util.module_from_spec(spec);spec.loader.exec_module(gui)
def window(p):
    result=[]
    @ctypes.WINFUNCTYPE(wintypes.BOOL,wintypes.HWND,wintypes.LPARAM)
    def visit(h,_):
        pid=wintypes.DWORD()
        gui.ui.GetWindowThreadProcessId(h,ctypes.byref(pid))
        if pid.value==p.pid and gui.ui.IsWindowVisible(h):result.append(h)
        return True
    gui.ui.EnumWindows(visit,0)
    return result[0] if result else 0

def cartridge(path, size=512*1024):
    rom=bytearray(size)
    rom[32768:]=os.urandom(size-32768)
    # Set the backdrop to bright red and keep the CPU running.
    code=bytes.fromhex("78 A9 80 8D 00 21 9C 21 21 A9 1F 8D 22 21 9C 22 21 A9 0F 8D 00 21 80 FE")
    rom[:len(code)]=code
    rom[0x7fc0:0x7fd5]=b"DIRECT TRANSFER TEST "
    rom[0x7fd5:0x7fdc]=bytes((0x20,0,size.bit_length()-11,0,1,0,0))
    rom[0x7fdc:0x7fe0]=bytes.fromhex("FF FF 00 00")
    rom[0x7ffc:0x7ffe]=bytes.fromhex("00 80")
    path.write_bytes(rom)

def run(exe, server, screenshots, transport_filter, directory_exe):
    def capture(name, h):
        gui.screenshot(screenshots, name, h)

    def room(h):
        return any(gui.matches(h,x+6,y+130,"PLAYER SELECT") for x,y in ((5,20),(30,30)))

    with tempfile.TemporaryDirectory() as td, ExitStack() as stack:
        work=Path(td)
        def process(args,cwd=td,env=None):
            p=subprocess.Popen(args,cwd=cwd,env=env,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
            def stop():
                if p.poll() is None:p.kill()
                p.wait()
            stack.callback(stop)
            return p
        cfg=work/"master.json";cfg.write_text('{"netplay_port":0}')
        m=process([str(directory_exe.resolve()),"--config",str(cfg),"--port","0"])
        url=m.stdout.readline().decode().split()[-1]
        masterport=int(m.stdout.readline().split()[-1])
        cfg=work/"server.conf";cfg.write_text("rom_transfer=all\ntimeout_seconds=300\nmaster_name=LOCAL SNES\nmaster_url="+url+"/heartbeat\n")
        s=process([str(server.resolve()),"--bind","127.0.0.1:0","--config",str(cfg)])
        port=int(s.stdout.readline().split(b":")[-1].split()[0])
        obs=stack.enter_context(socket.create_connection(("127.0.0.1",port),3))
        obs.sendall(b"ID\xde138n\x01FOBSERVER\0")
        gui.query(obs,b"OBSERVER",b"/CREATE TEST GAME",b"\x38J\0")
        gui.wait(lambda:json.load(urlopen(url+"/api/v1/games")),"registration")
        def client(name,port,udp):
            path=work/name;path.mkdir();shutil.copyfile(str(exe),str(path/"client.exe"))
            (path/"zsnesw.cfg").write_text("VideoModeWin = 3\n")
            env=dict(os.environ,ZSNES_TEST_GUI_MOUSE="1",ZSNES_NETPLAY_TEST_PORT=str(port))
            p=process([str(path/"client.exe"),"/"+("U" if udp else "T")+"CCN2",name,str(path),"127.0.0.1"],str(path),env)
            h=gui.wait(lambda:window(p),"window for "+name)
            return p,h
        transports=(False,True) if not transport_filter else (transport_filter=="udp",)
        for udp in transports:
            tag="U" if udp else "T"
            transport="udp" if udp else "tcp"
            p,h=client("MASTER"+tag,masterport,udp)
            gui.wait(lambda:gui.matches(h,7,22,"SERVERS"),"server list title")
            gui.wait(lambda:gui.matches(h,12,44,"LOCAL SNES"),"server row")
            gui.wait(lambda:gui.matches(h,144,44,"1/128") and gui.matches(h,204,44,"1"),
                     "server user limit and total games columns")
            capture("master-servers-"+transport,h)
            gui.click(h,25,46)
            gui.wait(lambda:gui.matches(h,12,158,"SERVER LOCAL SNES") and
                     gui.matches(h,12,174,"USERS 1/128") and gui.matches(h,12,182,"TOTAL GAMES 1"),"selected server details")
            capture("master-server-details-"+transport,h)
            gui.click(h,35,206)
            gui.wait(lambda:gui.matches(h,7,22,"WAITING GAMES"),"waiting game list title")
            gui.wait(lambda:gui.matches(h,12,44,"TEST GAME"),"waiting game")
            capture("waiting-games-"+transport,h)
            gui.click(h,25,46)
            gui.wait(lambda:gui.matches(h,12,158,"SERVER LOCAL SNES") and
                     gui.matches(h,12,166,"GAME #0 TEST GAME"),"waiting game and server details")
            capture("waiting-game-details-"+transport,h)
            for _ in range(8):
                gui.click(h,239,192)
                if any(gui.matches(h,12,y,line) for y in range(158,191,8)
                       for line in ("CREATOR OBSERVER", "VERSION 1.38N", "P1 OBSERVER")):
                    break
            else:
                capture("waiting-game-scroll-diagnostic-"+transport,h)
                raise AssertionError("scroll waiting game details")
            capture("waiting-game-details-scrolled-"+transport,h)
            gui.click(h,154,206)
            gui.wait(lambda:gui.matches(h,12,44,"TEST GAME"),"refreshed waiting game")
            capture("waiting-games-refreshed-"+transport,h)
            time.sleep(.35)
            gui.click(h,25,46)
            if udp:gui.click(h,25,46)
            else:gui.send(h,0x100,13,0)
            def joined():
                obs.sendall(b"\2OBSERVER>/GAMEINFO 1 U\0")
                return b"MASTER"+tag.encode() in gui.query(obs,b"OBSERVER",b"/MYIP",b"YOUR IP")
            gui.wait(joined,"directory handoff")
            gui.wait(lambda:room(h),"directory join room controls")
            capture("directory-joined-"+transport,h)
            p.kill();p.wait()
            print("Verified directory join via "+tag,flush=True)
        # Exercise the actual client-side admission decision before seat assignment.
        owner=stack.enter_context(socket.create_connection(("127.0.0.1",port),3))
        owner.sendall(b"ID\xde138n\x01FOWNER\0")
        gui.query(owner,b"OWNER",b"/MYIP",b"YOUR IP")
        owner.sendall(b"\x0acart.sfc\0")
        status=gui.query(owner,b"OWNER",b"/GAMEINFO",b"GAME #")
        gameid=int(status.split(b"GAME #")[-1].split()[0])
        p,h=client("ROMGUEST",port,False)
        gui.wait(lambda:gui.matches(h,12,90,"GAME"),"cartridge admission lobby")
        def rejected():
            px=gui.screen(h)
            return any("LOCAL ROM REQUIRED" in gui.read_line(px,12,35+8*j,36) for j in range(5))
        def try_join():
            gui.type_line(h,"/J "+str(gameid))
        try_join()
        gui.wait(rejected,"room transfer disabled, local cartridge missing")
        capture("admission-missing-rom",h)
        gui.query(owner,b"OWNER",b"/ROM ON",b"ROM TRANSFER ON")
        gui.type_line(h,"/MYIP")
        try_join()
        def rejected_twice():
            px=gui.screen(h)
            return sum("LOCAL ROM REQUIRED" in gui.read_line(px,12,35+8*j,36) for j in range(5))>=2
        gui.wait(rejected_twice,"room enabled transfer but receiving client opted out")
        capture("admission-transfer-opt-out",h)
        (work/"ROMGUEST"/"cart.sfc").write_bytes(bytes(32768))
        gui.query(owner,b"OWNER",b"/ROM OFF",b"ROM TRANSFER OFF")
        gui.type_line(h,"LOBBY ONLY MARKER")
        gui.wait(lambda: any("LOBBY ONLY MARKER" in gui.read_line(gui.screen(h),12,35+8*j,36)
                             for j in range(5)), "lobby marker before room join")
        capture("lobby-chat-before-join",h)
        try_join()
        gui.wait(lambda: room(h), "admission with a local cartridge and transfer off")
        for x,y in ((5,20),(30,30)):
            if gui.matches(h,x+6,y+130,"PLAYER SELECT"):
                pixels=gui.screen(h)
                history=" ".join(gui.read_line(pixels,x+8,y+17+8*j,28) for j in range(12))
                assert "LOBBY ONLY MARKER" not in history and "LOCAL ROM REQUIRED" not in history, history
        capture("admission-local-rom",h)
        p.kill();p.wait()
        owner.sendall(b"\x02OWNER>/L\0")
        gui.query(owner,b"OWNER",b"/MYIP",b"YOUR IP")
        owner.sendall(b"\x0asplit.1\0")
        status=gui.query(owner,b"OWNER",b"/GAMEINFO",b"GAME #")
        gameid=int(status.split(b"GAME #")[-1].split()[0])
        p,h=client("SPLIT",port,False)
        gui.wait(lambda:gui.matches(h,12,90,"GAME"),"split cartridge admission lobby")
        (work/"SPLIT"/"split.1").write_bytes(bytes(32768))
        try_join()
        try:
            gui.wait(lambda:any(gui.matches(h,x+6,y+130,"PLAYER SELECT") for x,y in ((5,20),(30,30))),
                     "admission with a local split cartridge and transfer off")
        except AssertionError:
            px=gui.screen(h)
            lines=[gui.read_line(px,12,35+8*j,36) for j in range(5)]
            raise AssertionError((gameid, lines))
        capture("admission-split-rom",h)
        p.kill();p.wait()
        print("Verified missing-ROM rejection and admission with local single-file and split cartridges.",flush=True)
        for udp in transports:
            tag="U" if udp else "T"
            transport="udp" if udp else "tcp"
            host,h=client("HOST"+tag,port,False)
            guest,g=client("GUEST"+tag,port,True)
            def lobby(h):return gui.matches(h,12,90,"GAME")
            gui.wait(lambda:lobby(h) and lobby(g),"two lobby clients")
            with socket.socket(socket.AF_INET,socket.SOCK_DGRAM if udp else socket.SOCK_STREAM) as free:
                free.bind(("127.0.0.1",0));directport=free.getsockname()[1]
            gui.type_line(h,"/MODE P2P "+transport.upper()+" "+str(directport))
            time.sleep(.25)
            gui.type_line(h,"/CREATE DIRECT"+tag)
            def listed():
                report=gui.query(obs,b"OBSERVER",b"/G ZR",b"TEST GAME")
                if b"DIRECT"+tag.encode() not in report:
                    report+=gui.query(obs,b"OBSERVER",b"/MYIP",b"YOUR IP")
                for row in report.split(b"\0"):
                    if b"DIRECT"+tag.encode() in row:return int(row.split(b"#")[-1].split()[0])
            game=gui.wait(listed,"reachable direct room")
            info=b"/GAMEINFO 1 #"+str(game).encode()+b" C"
            gui.query(obs,b"OBSERVER",info,
                      b"CONNECTION P2P "+transport.upper().encode()+b" "+str(directport).encode())
            gui.type_line(g,"/J "+str(game))
            def gone():
                gui.query(obs,b"OBSERVER",b"/MYIP",b"YOUR IP")
                reply=gui.query(obs,b"OBSERVER",info,b"\0")
                return b"GAME NOT FOUND" in reply or b"GAME NOT FOUND" in gui.query(obs,b"OBSERVER",b"/MYIP",b"YOUR IP")
            gui.wait(gone,"both peers left the broker")
            gui.wait(lambda:room(h) and room(g),"direct netplay interfaces")
            gui.type_line(g,"DIRECT CHAT")
            def delivered():
                return any(gui.matches(h,x+8,y+17+row*8,"GUEST"+tag+">DIRECT CHAT")
                           for x,y in ((5,20),(30,30)) for row in range(12))
            gui.wait(delivered,"message on the direct socket")
            capture("p2p-chat-"+transport,h)
            print("Verified two-client direct "+transport.upper()+" handshake, handoff and chat.",flush=True)
            cartridge(work/("HOST"+tag)/"direct.sfc")

            def choose_rom(handle):
                gui.click(handle,27,8)
                gui.click(handle,30,24)
                gui.wait(lambda:gui.matches(handle,7,22,"LOAD GAME"),"direct ROM file chooser")
                gui.wait(lambda:gui.matches(handle,12,48,"DIRECT"),"direct ROM file entry")
                gui.click(handle,35,49)
                gui.click(handle,211,192)

            def chat_count(handle, message):
                return sum(gui.matches(handle,x+8,y+17+row*8,message)
                           for x,y in ((5,20),(30,30)) for row in range(12))

            guest_cartridge=work/("GUEST"+tag)/"direct.sfc"
            cartridge(guest_cartridge,32768)
            choose_rom(g)
            gui.wait(lambda:room(h) and room(g) and chat_count(g,"BLOCKED BY ROOM STARTMODE"),
                     "creator-only direct room rejects guest ROM load")
            capture("p2p-startmode-host-"+transport,g)
            guest_cartridge.unlink()

            choose_rom(h)
            gui.wait(lambda:room(h) and room(g) and chat_count(h,"FILE NOT FOUND"),
                     "missing direct ROM keeps both rooms open")
            capture("p2p-missing-rom-host-"+transport,h)
            capture("p2p-missing-rom-guest-"+transport,g)
            for window_handle in (h,g):
                gui.click(window_handle,208,8)
                gui.click(window_handle,206,82)
                if window_handle==h:
                    gui.wait(lambda:gui.matches(h,140,85,"ROM XFER"),"ROM XFER About label")
                    assert gui.matches(h,79,85,"PAGEFAULT"), "ROM XFER overlaps Pagefault's credit"
                    capture("about-rom-xfer-"+transport,h)
                gui.click(window_handle,211,87)
                gui.click(window_handle,234,24)
            choose_rom(h)
            started=time.monotonic()
            def progress(handle, label):
                if not gui.matches(handle,54,86,"ROM TRANSFER") or not gui.matches(handle,57,99,label):
                    return False
                px=gui.screen(handle)
                return px(64,119)!=px(169,119)
            gui.wait(lambda:progress(g,"RECEIVING ROM"),"receiving ROM progress bar advances")
            capture("p2p-rom-progress-receiving-"+transport,g)
            gui.wait(lambda:progress(h,"SENDING ROM"),"sending ROM progress bar advances")
            capture("p2p-rom-progress-sending-"+transport,h)
            def red(h):
                pixel=gui.screen(h)(128,112)&0xffffff
                return pixel >= 0xe00000 and pixel&0xffff < 0x1000
            gui.wait(lambda:red(h) and red(g),"direct ROM loaded and rendered on both peers",35)
            assert not guest_cartridge.exists()
            capture("p2p-rom-rendered-host-"+transport,h)
            capture("p2p-rom-rendered-guest-"+transport,g)
            print("Verified in-memory direct {} 512 KiB ROM transfer in {:.2f}s.".format(
                transport.upper(),time.monotonic()-started),flush=True)
            gui.send(h,0x100,27,0)
            time.sleep(.3)
            gui.send(h,0x101,27,0)
            try:
                gui.wait(lambda:room(h) and room(g),"Esc returns both direct peers to the netplay interface")
            except AssertionError:
                capture("p2p-esc-diagnostic-host-"+transport,h)
                capture("p2p-esc-diagnostic-guest-"+transport,g)
                raise
            gui.type_line(g,"BACK IN ROOM")
            gui.wait(lambda:chat_count(h,"GUEST"+tag+">BACK IN ROOM"),"direct chat after Esc")
            capture("p2p-esc-return-host-"+transport,h)
            capture("p2p-esc-return-guest-"+transport,g)
            blocked="BLOCKED BY ROOM STARTMODE"
            previous_blocks=chat_count(g,blocked)
            gui.click(g,27,8)
            gui.click(g,30,32)
            gui.click(g,245,130)
            try:
                gui.wait(lambda:room(h) and room(g) and chat_count(g,blocked)>previous_blocks,
                         "creator-only direct room rejects guest Run")
            except AssertionError:
                capture("p2p-run-diagnostic-host-"+transport,h)
                capture("p2p-run-diagnostic-guest-"+transport,g)
                raise
            capture("p2p-startmode-resume-"+transport,g)
            gui.click(h,27,8)
            gui.click(h,30,32)
            gui.wait(lambda:red(h) and red(g),"creator can resume direct gameplay")
            capture("p2p-resumed-"+transport,h)
            print("Verified Esc, creator-only Run and direct {} resume.".format(transport.upper()),flush=True)
            host.kill();host.wait();guest.kill();guest.wait()
if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("client",type=Path,nargs="?",default=gui.emulator/"zsnes-1.38N"/"zsnes138n.exe")
    parser.add_argument("--server",type=Path,default=gui.default_server)
    parser.add_argument("--screenshots",type=Path)
    parser.add_argument("--transport",choices=("tcp","udp"))
    parser.add_argument("--directory",type=Path,default=directory_binary())
    args=parser.parse_args()
    run(args.client,args.server,args.screenshots,args.transport,args.directory)
