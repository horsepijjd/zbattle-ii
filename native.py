"""ZBattle II's ZSNES lobby protocol over TCP and reliable ZSNES UDP."""
import socket
import socketserver
import threading
import time
from directory_log import log


def packet(op, text):
    return bytes([op])+text.encode("ascii","replace").replace(b"\0",b"")+b"\0"


def occupancy(row):
    if row["user_limit"] is not None:
        return "{users}/{user_limit}".format(**row)
    return str(row["users"])


def total_games(row):
    return str(row["total_games"]) if row["total_games"] is not None else "-"


def native_log(directory, address, transport, session):
    settings = directory.log_settings
    if settings["native"]:
        peer = " from "+address[0] if settings["include_ip"] else ""
        log.info("Native %s %s %s%s", transport, "enhanced" if session.enhanced else "classic",
                 "connected" if session.identified else "disabled", peer)


class Session:
    def __init__(self, directory):
        self.directory = directory
        self.buf = bytearray()
        self.identified = False
        self.waiting = False
        self.rows = []
        self.page = 0
        self.enhanced = False
        self.last = time.monotonic()

    def listing(self):
        self.rows = self.directory.listing()["games" if self.waiting else "servers"][:4096]
        self.page = 0
        if not self.enhanced:
            return packet(2,"\r\n"*12)+self.more()
        out = bytearray(packet(56,"M"+str(int(self.waiting)))+packet(56,"C"))
        for i,r in enumerate(self.rows):
            if self.waiting:
                cols = [r["name"],str(r["players"])+"/"+str(r["limit"]),r["transport"],r["server"],r["version"]]
            else:
                # Keep the legacy users and waiting columns for older directory clients.
                stats = "{user_limit}/{total_games}".format(**r) if r["user_limit"] is not None else ""
                cols = [r["name"],str(r["users"]),str(r["waiting"]),r["address"],stats]
            out.extend(packet(56,"+"+str(i)+"\t"+"\t".join(col.replace("\t"," ")[:127] for col in cols)))
        return out+packet(56,"E")

    def more(self):
        # Stock ZSNES displays 28 characters per chat row and twelve rows at once.
        out = bytearray()
        text = self.directory.classic_text
        if not self.page:
            out.extend(packet(2,text["games_heading" if self.waiting else "servers_heading"]))
        if not self.rows:
            out.extend(packet(2,text["empty"]))
        for r in self.rows[self.page:self.page+2]:
            out.extend(packet(2,r["name"][:28]))
            out.extend(packet(2,r["address"]))
            if self.waiting:
                out.extend(packet(2,"#{}  {}/{}  {} {}".format(r["id"],r["players"],r["limit"],r["version"],r["transport"])))
            else:
                out.extend(packet(2,"{} {}  {} {}".format(text["users"], occupancy(r), text["total_games"], total_games(r))))
        self.page += 2
        out.extend(packet(2,text["more" if self.page < len(self.rows) else "end"]))
        return out

    def feed(self, data):
        self.last = time.monotonic()
        self.buf.extend(data)
        out = bytearray()
        if not self.identified:
            if len(self.buf)<9:
                return out
            h = bytes(self.buf[:9])
            del self.buf[:9]
            if h[:3]!=b"ID\xde" or not h[3:6].isdigit():
                raise ValueError("invalid handshake")
            self.enhanced = h[6:7].lower()==b"n"
            if not self.directory.modes["enhanced" if self.enhanced else "classic"]:
                return packet(33, self.directory.classic_text["disabled"])
            self.identified = True
            out.extend(h[:8]+(b"BZBATTLE\0" if self.enhanced else b"\1"))
            if not self.enhanced:
                out.extend(packet(2,self.directory.classic_text["greeting"]))
            out.extend(self.listing())
        while self.buf:
            op = self.buf[0]
            if op == 255:
                raise EOFError()
            if op == 1:
                del self.buf[0]
                continue
            if op != 2:
                raise ValueError("directory accepts chat commands")
            end = self.buf.find(0,1)
            if end < 0:
                if len(self.buf)>256:
                    raise ValueError("chat too long")
                break
            msg = bytes(self.buf[1:end]).partition(b">")[2].strip().upper()
            del self.buf[:end+1]
            if msg in (b"WAITING",b"SERVERS",b"R"):
                if msg!=b"R":
                    self.waiting=msg==b"WAITING"
                out.extend(self.listing())
            elif self.enhanced and msg.startswith(b"DETAIL ") and msg[7:].isdigit():
                index=int(msg[7:])
                if index<len(self.rows):
                    row=self.rows[index]
                    out.extend(packet(56,"D"+str(index)))
                    lines=["SERVER "+(row["server"] if self.waiting else row["name"])]
                    if self.waiting:
                        lines.append("GAME #"+str(row["id"])+" "+row["name"])
                    lines.extend(["ADDRESS "+row["address"], "USERS "+occupancy(row),
                                  "TOTAL GAMES "+total_games(row)])
                    if self.waiting:
                        lines.extend(row["details"] or [
                            "PLAYERS {}/{}".format(row["players"],row["limit"]),
                            "VERSION "+row["version"],"CONNECTION "+row["transport"]])
                    for line in lines:out.extend(packet(56,":"+line))
                    out.extend(packet(56,"d"))
            elif self.enhanced and msg.startswith(b"/PICK ") and msg[6:].isdigit():
                index = int(msg[6:])
                if index<len(self.rows):
                    out.extend(packet(56,"@"+self.rows[index]["url"]))
            elif not self.enhanced and msg in (b"",b"MORE"):
                out.extend(self.more())
        return out


class TCPHandler(socketserver.BaseRequestHandler):
    def handle(self):
        session = Session(self.server.directory)
        logged = False
        self.request.settimeout(90)
        try:
            while True:
                data = self.request.recv(4096)
                if not data:
                    return
                reply = session.feed(data)
                if not logged and (session.identified or reply.startswith(b"!")):
                    native_log(self.server.directory, self.client_address, "TCP", session)
                    logged = True
                self.request.sendall(reply)
                if reply.startswith(b"!"):
                    return
        except (OSError,ValueError,EOFError):
            return


class TCP(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True


class Peer:
    def __init__(self,directory,dest):
        self.session = Session(directory)
        self.dest = dest
        self.recv = 1
        self.send = 0
        self.reorder = {}
        self.pending = {}
        self.output = bytearray(b"\1")
        self.oldest = 0

    def flush(self,sock,now):
        while self.output and (self.send-self.oldest)%256<15:
            data = self.output[:1024]
            del self.output[:len(data)]
            self.pending[self.send] = [0, bytes([1,self.send])+data]
            self.send=(self.send+1)%256
        for p in self.pending.values():
            if now-p[0] >= .15:
                sock.sendto(p[1],self.dest)
                p[0]=now


class UDP(socketserver.UDPServer):
    def service_actions(self):
        now=time.monotonic()
        for addr,p in list(self.peers.items()):
            if now-p.session.last>90:
                del self.peers[addr]
            else:
                try: p.flush(self.socket,now)
                except OSError: del self.peers[addr]


class UDPHandler(socketserver.BaseRequestHandler):
    def handle(self):
        data,sock=self.request
        addr=self.client_address
        peers=self.server.peers
        try:
            if addr not in peers:
                if len(peers)>=256 or data not in (b"\1\0\1", b"\1\0\1N"):
                    return
                dest=addr if data.endswith(b"N") else (addr[0],self.server.server_address[1],*addr[2:])
                peers[addr]=Peer(self.server.directory,dest)
            p=peers[addr]
            if data==b"\x18N":
                del peers[addr]
                return
            if len(data)==2 and data[0]==2:
                p.pending.pop(data[1],None)
                while p.oldest!=p.send and p.oldest not in p.pending:
                    p.oldest=(p.oldest+1)%256
            elif 2<len(data)<=2050 and data[0]==1:
                seq=data[1]
                diff=(seq-p.recv)%256
                if 15<=diff<128: return
                sock.sendto(bytes([2,seq]),p.dest)
                if diff<15: p.reorder.setdefault(seq,data[2:])
                while p.recv in p.reorder:
                    identified = p.session.identified
                    reply = p.session.feed(p.reorder.pop(p.recv))
                    if not identified and (p.session.identified or reply.startswith(b"!")):
                        native_log(self.server.directory, addr, "UDP", p.session)
                    p.output.extend(reply)
                    if len(p.output)>1024*1024: raise ValueError("slow receiver")
                    p.recv=(p.recv+1)%256
            p.flush(sock,time.monotonic())
        except (OSError,EOFError,ValueError):
            peers.pop(addr,None)


def listen(directory,host,port):
    listeners=[]
    if not (directory.modes["classic"] or directory.modes["enhanced"]):
        return listeners
    for mode,cls,handler in (("udp",UDP,UDPHandler),("tcp",TCP,TCPHandler)):
        if directory.modes[mode]:
            if ":" in host:
                cls=type(cls.__name__+"6",(cls,),{"address_family":socket.AF_INET6})
            server=cls((host,port),handler)
            server.directory=directory
            server.peers={}
            port=server.server_address[1]
            threading.Thread(target=server.serve_forever,args=(.05,),daemon=True).start()
            listeners.append(server)
    return listeners
