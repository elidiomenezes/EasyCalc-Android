import concurrent.futures as cf
import datetime, os, pathlib, socket, sqlite3, subprocess, sys, tempfile, threading, time

def wire(mti, fields):
    bitmap=sum(1 << (64-k) for k in fields)
    return (mti+f"{bitmap:016X}"+''.join((f"{len(v):02d}" if k==2 else '')+v for k,v in sorted(fields.items()))).encode()
def frame(s): return len(s).to_bytes(2,'big')+s
def readn(s,n):
    out=b''
    while len(out)<n:
        b=s.recv(n-len(out))
        if not b: raise RuntimeError("EOF")
        out+=b
    return out
def readframe(s): return readn(s,int.from_bytes(readn(s,2),'big'))
def port():
    with socket.socket() as s:
        s.bind(('127.0.0.1',0)); return s.getsockname()[1]

day=datetime.datetime.now(datetime.timezone.utc).strftime('%m%d')
def run(binary,schema,expected='fixed'):
    with tempfile.TemporaryDirectory() as tmp, socket.socket() as listener:
        db=pathlib.Path(tmp)/'db.sqlite'
        with sqlite3.connect(db) as c: c.executescript(pathlib.Path(schema).read_text())
        listener.bind(('127.0.0.1',0)); listener.listen(16); listener.settimeout(5)
        upstream=listener.getsockname()[1]; local=port()
        env=dict(os.environ,ISO8583_DB_PATH=str(db),ISO8583_UPSTREAM_TIMEOUT_MS='10000')
        with open(pathlib.Path(tmp)/'gateway.log','w+') as log:
            proc=subprocess.Popen([binary,f'127.0.0.1:{local}',f'127.0.0.1:{upstream}'],env=env,stdout=log,stderr=log)
            try:
                for _ in range(100):
                    try:
                        with socket.create_connection(('127.0.0.1',local),.1): break
                    except OSError: time.sleep(.03)
                else: raise AssertionError('gateway did not start')
                base={2:'4111111111111111',4:'000000000500',13:day,42:'MERCHANT0000001'}
                def exercise(stan, count, hold_lock):
                    rrn='123456'+stan
                    request=wire('0100',{**base,11:stan,37:rrn})
                    response=wire('0110',{11:stan,13:day,37:rrn,39:'00'})
                    barrier=threading.Barrier(count+1)
                    def client():
                        with socket.create_connection(('127.0.0.1',local),5) as s:
                            s.settimeout(10); barrier.wait(5)
                            s.sendall(frame(request))
                            assert readframe(s)==response
                    def host(s):
                        with s:
                            s.settimeout(10)
                            assert readframe(s)==request
                            s.sendall(frame(response))
                    with cf.ThreadPoolExecutor(max_workers=count*2) as pool:
                        lock=sqlite3.connect(db)
                        try:
                            if hold_lock: lock.execute('BEGIN IMMEDIATE')
                            clients=[pool.submit(client) for _ in range(count)]
                            barrier.wait(5)
                            hosts=[pool.submit(host,listener.accept()[0]) for _ in range(count)]
                            # Hold a competing SQLite writer lock while both workers reach
                            # their persistence path. WAL permits their unprotected SELECTs.
                            if hold_lock: time.sleep(.4)
                        finally:
                            lock.commit(); lock.close()
                        for f in clients+hosts: f.result(12)
                    with sqlite3.connect(db) as c:
                        rows=c.execute('SELECT id,status,outcome_code FROM transactions WHERE stan=? AND rrn=? ORDER BY id',(stan,rrn)).fetchall()
                    print(f'{expected}: STAN={stan}, clients={count}, rows={rows}',flush=True)
                    return rows
                assert len(exercise('000001',1,False))==1
                rows=exercise('000002',2,True)
                if expected=='broken':
                    assert len(rows)==2 and rows[0][1] in ('PENDING','APPROVED') and rows[1][1]=='APPROVED', rows
                else:
                    if len(rows)>1:
                        print(f'FAIL: Duplicate transaction records detected (expected 1, found {len(rows)})',flush=True)
                        return 1
                    assert len(rows)==1 and rows[0][1]=='APPROVED',rows
                print('PASS: expected concurrency outcome observed',flush=True)
            finally:
                proc.terminate()
                try: proc.wait(3)
                except subprocess.TimeoutExpired: proc.kill();proc.wait()
                log.seek(0); print(log.read())
if __name__=='__main__':
    if len(sys.argv) not in (3,4) or (len(sys.argv)==4 and sys.argv[3] not in ('fixed','broken')):
        sys.exit('Usage: reproduce.py GATEWAY SCHEMA [fixed|broken]')
    sys.exit(run(*sys.argv[1:]))
