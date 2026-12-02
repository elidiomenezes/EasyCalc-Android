import sys, socket, struct, threading, subprocess, tempfile, sqlite3, os, time, datetime, pathlib
binary,schema=sys.argv[1:]
def encode(m,f):
    n=128 if max(f)>64 else 64
    b=sum(1<<(n-k) for k in f)
    if n==128:b|=1<<127
    return (m+format(b,'0%dX'%(n//4))+''.join((''+str(len(v)).zfill(2) if k==2 else '')+v for k,v in sorted(f.items()))).encode()
def read(s,n):
    a=b''
    while len(a)<n:
        b=s.recv(n-len(a))
        if not b:raise EOFError()
        a+=b
    return a
def recv(s):return read(s,struct.unpack('!H',read(s,2))[0])
def send(s,b):s.sendall(struct.pack('!H',len(b))+b)
def decode(b):
    s=b.decode();m=s[:4];n=128 if int(s[4],16)&8 else 64;p=4+n//4;bits=int(s[4:p],16);f={}
    for k in range(2,n+1):
        if not bits&(1<<(n-k)):continue
        l={3:6,4:12,7:10,11:6,12:6,13:4,14:4,37:12,39:2,41:8,42:15,49:3}.get(k)
        if k==2:l=int(s[p:p+2]);p+=2
        if l is None:raise ValueError(k)
        f[k]=s[p:p+l];p+=l
    assert p==len(s)
    return m,f
auth=socket.socket();auth.bind(('127.0.0.1',0));auth.listen()
records=[]
def serve():
    while True:
        c,_=auth.accept()
        def handle(c):
            with c:
                try:
                    raw=recv(c);records.append(raw);m,f=decode(raw);f[39]='00';send(c,encode(m[:2]+str(int(m[2])+1)+m[3],f))
                except EOFError:pass
        threading.Thread(target=handle,args=(c,),daemon=True).start()
threading.Thread(target=serve,daemon=True).start()
sock=socket.socket();sock.bind(('127.0.0.1',0));port=sock.getsockname()[1];sock.close()
y=datetime.datetime.now(datetime.timezone.utc).year%100
cases=[('valid','0200','000000','0601',f'{y:02d}12','00'),('expired','0200','000000','0601',f'{y:02d}05','54'),('same_month','0200','000000','0131',f'{y:02d}01','00'),('boundary','0200','000000','0201',f'{y:02d}01','54'),('preauth_expired','0100','600000','0601',f'{y:02d}05','54'),('other_pc_expired','0200','400000','0601',f'{y:02d}05','54'),('missing_expiry','0200','000000','0601',None,'00'),('malformed_month','0200','000000','0601',f'{y:02d}13','30'),('advice_exempt','0220','000000','0601',f'{y:02d}05','00'),('reversal_exempt','0420','000000','0601',f'{y:02d}05','00')]
with tempfile.TemporaryDirectory() as d:
    db=d+'/db.sqlite'
    with sqlite3.connect(db) as conn:conn.executescript(pathlib.Path(schema).read_text())
    p=subprocess.Popen([binary,f'127.0.0.1:{port}',f'127.0.0.1:{auth.getsockname()[1]}'],env=dict(os.environ,ISO8583_DB_PATH=db))
    try:
        for _ in range(80):
            try:
                with socket.create_connection(('127.0.0.1',port),.2):break
            except OSError:time.sleep(.1)
        else:raise RuntimeError('startup failed')
        failures=[]
        for i,(name,m,pc,date,exp,want) in enumerate(cases):
            f={2:'4111111111111111',3:pc,4:'000000002500',7:'0601120000',11:f'{i+1:06d}',13:date,37:f'{i+1:012d}',41:'TERM0001',42:'MERCHANT0000001',49:'566'}
            if exp is not None:f[14]=exp
            raw=encode(m,f);start=len(records)
            with socket.create_connection(('127.0.0.1',port),3) as c:
                c.settimeout(3);send(c,raw);rm,rf=decode(recv(c))
            count=len(records)-start
            ok=rf.get(39)==want and count==int(want=='00') and rm==m[:2]+str(int(m[2])+1)+m[3] and rf.get(11)==f[11] and rf.get(37)==f[37]
            print(name,'PASS' if ok else 'FAIL', 'code',rf.get(39),'forwarded',count,flush=True)
            if not ok:failures.append(name)
        expected=[c[0] for c in cases if c[-1]!='00']
        print('Observed failures:',failures,flush=True)
        assert failures==expected, (failures,expected)
        print('NEGATIVE CONTROL PASSED: canonical fails exactly the new requirements',flush=True)
    finally:p.terminate();p.wait(timeout=5)
