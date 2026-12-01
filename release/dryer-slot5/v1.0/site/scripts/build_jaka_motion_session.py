"""Build shared session executable; invalid-mode self-check never logs in."""
import hashlib,json,os,subprocess
from pathlib import Path

def main():
    root=Path(__file__).resolve().parents[1]
    include=Path('/home/yikun/ws/SDK v2.2.2/04 Linux/c&c++/inc_of_c++')
    library=Path('/home/yikun/JAKA/lib')
    source=root/'native/jaka_motion_session.cpp'
    binary=root/'native/jaka_motion_session'
    temporary=binary.with_suffix('.building')
    def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
    subprocess.run(['g++','-std=c++14','-O2',str(source),'-I'+str(include),'-L'+str(library),
        '-Wl,--disable-new-dtags,-rpath,'+str(library),'-Wl,-z,now','-ljakaAPI','-pthread','-o',str(temporary)],check=True)
    result=subprocess.run([str(temporary),'invalid'],env=dict(os.environ,LD_LIBRARY_PATH=str(library),LD_BIND_NOW='1'),capture_output=True,timeout=10)
    if result.returncode!=2:raise RuntimeError('SHARED_SESSION_LOADER_CHECK_FAILED')
    temporary.replace(binary)
    proof=dict(binary_sha256=sha(binary),source_sha256=sha(source),sdk_header_sha256=sha(include/'JAKAZuRobot.h'),
               sdk_library_sha256=sha(library/'libjakaAPI.so'),motion_sent=False,controller_connected=False)
    binary.with_suffix('.build.json').write_text(json.dumps(proof,indent=2)+'\n')
    print(json.dumps(proof))

if __name__=='__main__':main()
