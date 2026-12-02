#!/usr/bin/env python3
"""Instructor-only black-box merchant permissions acceptance suite."""
import os, sys, sqlite3, socket, tempfile, subprocess, time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"day05"))
from test_regression import encode, readframe, free_port, run_gateway, Authorizer, DAY
BIN, SCHEMA=sys.argv[1:3]
def main():
    failures=[]
    with tempfile.TemporaryDirectory() as td:
        db=Path(td)/"payments.sqlite"
        with sqlite3.connect(db) as c:
            c.executescript(Path(SCHEMA).read_text())
            c.execute("INSERT INTO transactions(stan,rrn,transaction_date,operation,status,created_at) VALUES('999999','999999999999','2020-01-01','FINANCIAL','APPROVED','2020-01-01')")
            old=c.execute("SELECT * FROM transactions").fetchall()
            c.executescript(Path(SCHEMA).read_text())
            assert c.execute("SELECT * FROM transactions").fetchall()==old
            c.execute("INSERT INTO merchant_permissions VALUES('MERCHANT0000003','010031')")
        expected={}
        auth=Authorizer(lambda payload:expected[payload])
        port=free_port()
        p=run_gateway(db,port,auth.port,timeout=2000)
        i=0
        def check(s, name, mti, merchant, de3, code, forward, amount="000000000500", pan="4111111111111111"):
            nonlocal i
            i+=1
            f={11:f"{i:06d}",13:DAY,37:f"{i:012d}"}
            if mti!="0800":
                f.update({2:pan,3:de3,4:amount,42:merchant,49:"566"})
            req=encode(mti,f)
            reply_mti=mti[:2]+str(int(mti[2])+1)+mti[3:]
            reply=encode(reply_mti,{11:f[11],13:DAY,37:f[37],39:"00"})
            expected[req[2:]]=reply
            before=len(auth.received)
            s.sendall(req)
            got=readframe(s)
            actual=got[-2:].decode()
            observed=len(auth.received)-before
            ok=got[:4].decode()==reply_mti and actual==code and observed==int(forward)
            if forward: ok=ok and got==reply[2:] and auth.received[-1]==req[2:]
            if not ok: failures.append(name)
            print(("PASS" if ok else "FAIL")+f": {name}: expected {code}/{int(forward)}, got {actual}/{observed}",flush=True)
        try:
            with socket.create_connection(("127.0.0.1",port),timeout=2) as s:
                s.settimeout(4)
                a,b,c="MERCHANT0000001","MERCHANT0000002","MERCHANT0000003"
                check(s,"allowed extended purchase","0200",a,"4F0000","00",True)
                check(s,"denied same operation other merchant","0200",c,"4F0000","58",False)
                check(s,"account suffix ignored","0200",b,"4F1000","00",True)
                check(s,"ordinary purchase","0200",c,"000000","00",True)
                check(s,"refund","0200",a,"200000","00",True)
                check(s,"refund denied","0200",b,"200000","58",False)
                check(s,"different MTI same prefix","0100",a,"4F0000","58",False)
                check(s,"balance inquiry custom fixture","0100",c,"310000","00",True)
                check(s,"preauthorization","0100","MERCHANT0000004","600000","00",True)
                with sqlite3.connect(db) as conn:
                    conn.execute("DELETE FROM merchant_permissions WHERE merchant_ref=? AND transaction_type='02004F'",(a,))
                check(s,"live revocation","0200",a,"4F0000","58",False)
                with sqlite3.connect(db) as conn:
                    conn.execute("INSERT INTO merchant_permissions VALUES(?,?)",(c,"02004F"))
                check(s,"live grant","0200",c,"4F0000","00",True)
                check(s,"unknown merchant","0200","MERCHANT9999999","4F0000","03",False)
                check(s,"existing amount rule","0200",b,"4F0000","61",False,amount="000001000000")
                check(s,"existing PAN rule","0200",b,"4F0000","14",False,pan="4111111111111112")
                check(s,"advice unchanged","0220",c,"610000","00",True)
                check(s,"reversal unchanged","0420",c,"000000","00",True)
                check(s,"network unchanged","0800","","","00",True)
            with sqlite3.connect(db) as conn:
                assert conn.execute("SELECT * FROM transactions WHERE stan='999999'").fetchall()==old
                assert conn.execute("SELECT COUNT(*) FROM transactions WHERE stan=?",(f"{i:06d}",)).fetchone()[0]==0
                assert conn.execute("SELECT status,outcome_code FROM transactions WHERE stan='000001'").fetchone()==("APPROVED","00")
            assert not auth.errors,auth.errors
        finally:
            p.terminate()
            try:p.wait(timeout=3)
            except subprocess.TimeoutExpired:p.kill();p.wait()
            auth.close()
    print(f"{len(failures)} permission/regression failures: {failures}")
    return 1 if failures else 0
if __name__=="__main__":sys.exit(main())
