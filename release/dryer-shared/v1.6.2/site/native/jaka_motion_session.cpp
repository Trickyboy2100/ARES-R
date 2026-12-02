// Task-owned, serial SDK session. No auto-enable, reconnect, retry or resume.
#include "JAKAZuRobot.h"
#include <algorithm>
#include <chrono>
#include <cmath>
#include <csignal>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <thread>
#include <fcntl.h>
#include <poll.h>
#include <sys/file.h>
#include <unistd.h>

using Clock=std::chrono::steady_clock;
volatile std::sig_atomic_t stopping=0;
void stop_handler(int){stopping=1;}
void ok(int result,const char* name){if(result)throw std::runtime_error(std::string(name)+" rc="+std::to_string(result));}
double now(){return std::chrono::duration<double>(Clock::now().time_since_epoch()).count();}
std::string quote(const std::string& s){std::ostringstream o;o<<'"';for(unsigned char c:s){if(c=='"'||c=='\\')o<<'\\'<<c;else if(c<32)o<<"\\u"<<std::hex<<std::setw(4)<<std::setfill('0')<<int(c)<<std::dec;else o<<c;}o<<'"';return o.str();}
void joints(const JointValue& q){std::cout<<'[';for(int j=0;j<6;j++)std::cout<<(j?",":"")<<q.jVal[j];std::cout<<']';}
void pose(const CartesianPose& t){std::cout<<'['<<t.tran.x<<','<<t.tran.y<<','<<t.tran.z<<','<<t.rpy.rx<<','<<t.rpy.ry<<','<<t.rpy.rz<<']';}
double maxq(const JointValue&a,const JointValue&b){double d=0;for(int j=0;j<6;j++)d=std::max(d,std::abs(a.jVal[j]-b.jVal[j]));return d;}
double distance(const CartesianPose&a,const CartesianPose&b){return std::sqrt(std::pow(a.tran.x-b.tran.x,2)+std::pow(a.tran.y-b.tran.y,2)+std::pow(a.tran.z-b.tran.z,2));}
struct Sample{JointValue q{};CartesianPose tcp{},tool{};int tid=-1;BOOL inpos=false;};
Sample sample(JAKAZuRobot& robot){
 RobotStatus_simple status{};MotionStatus motion{};BOOL drag=false;Sample s;
 ok(robot.get_robot_status_simple(&status),"status");ok(robot.get_motion_status(&motion),"motion status");ok(robot.is_in_drag_mode(&drag),"drag");
 if(status.errcode||!status.powered_on||!status.enabled||motion.isInEstop||motion.isInCollision||motion.isOnLimit||drag)throw std::runtime_error("CONTROLLER_NOT_HEALTHY errcode="+std::to_string(status.errcode));
 int user=-1;ok(robot.get_user_frame_id(&user),"user frame");if(user!=0)throw std::runtime_error("USER_FRAME_MUST_BE_BASE_ZERO");
 ok(robot.get_actual_joint_position(&s.q),"joints");ok(robot.get_actual_tcp_position(&s.tcp),"TCP");ok(robot.get_tool_id(&s.tid),"tool ID");ok(robot.get_tool_data(s.tid,&s.tool),"tool");ok(robot.is_in_pos(&s.inpos),"in position");
 for(double v:s.q.jVal)if(!std::isfinite(v))throw std::runtime_error("NONFINITE_READBACK");
 double v[]={s.tcp.tran.x,s.tcp.tran.y,s.tcp.tran.z,s.tcp.rpy.rx,s.tcp.rpy.ry,s.tcp.rpy.rz,s.tool.tran.x,s.tool.tran.y,s.tool.tran.z,s.tool.rpy.rx,s.tool.rpy.ry,s.tool.rpy.rz};
 for(double x:v)if(!std::isfinite(x))throw std::runtime_error("NONFINITE_READBACK");return s;
}
struct Request{JointValue start{},goal{};CartesianPose target{};double tool[6]{},speed=0,acc=0,ori=0,ori_acc=0;int tid=-1;};
Request read_request(const std::string& path,const double* maximum){
 Request r;std::ifstream f(path);for(double&v:r.start.jVal)f>>v;f>>r.tid;for(double&v:r.tool)f>>v;
 f>>r.target.tran.x>>r.target.tran.y>>r.target.tran.z>>r.target.rpy.rx>>r.target.rpy.ry>>r.target.rpy.rz;
 std::string type;f>>type>>r.speed>>r.acc;for(double&v:r.goal.jVal)f>>v;f>>r.ori>>r.ori_acc;
 if(!f||type!="MoveL"||!(r.speed>0&&r.speed<=maximum[0]&&r.acc>0&&r.acc<=maximum[1]&&r.ori>0&&r.ori<=maximum[2]&&r.ori_acc>0&&r.ori_acc<=maximum[3]))throw std::runtime_error("INVALID_MOVEL_INPUT_OR_SPEED");
 std::string extra;if(f>>extra)throw std::runtime_error("TRAILING_INPUT");
 for(double v:r.start.jVal)if(!std::isfinite(v))throw std::runtime_error("NONFINITE_START");
 for(double v:r.goal.jVal)if(!std::isfinite(v))throw std::runtime_error("NONFINITE_GOAL");
 for(double v:r.tool)if(!std::isfinite(v))throw std::runtime_error("NONFINITE_TOOL");
 double p[]={r.target.tran.x,r.target.tran.y,r.target.tran.z,r.target.rpy.rx,r.target.rpy.ry,r.target.rpy.rz};for(double v:p)if(!std::isfinite(v))throw std::runtime_error("NONFINITE_TARGET");return r;
}
void bind(const Request&r,const Sample&s){
 if(!s.inpos)throw std::runtime_error("ROBOT_NOT_SETTLED");
 if(s.tid!=r.tid)throw std::runtime_error("TOOL_CHANGED");
 double tv[]={s.tool.tran.x,s.tool.tran.y,s.tool.tran.z,s.tool.rpy.rx,s.tool.rpy.ry,s.tool.rpy.rz};
 for(int i=0;i<6;i++){if(std::abs(tv[i]-r.tool[i])>1e-4)throw std::runtime_error("TOOL_CHANGED");if(std::abs(s.q.jVal[i]-r.start.jVal[i])>.000349066)throw std::runtime_error("START_CHANGED");}
}
int main(int argc,char**argv){
 if(argc!=6||(std::string(argv[1])!="--session"&&std::string(argv[1])!="--readonly-session"))return 2;
 const bool execute_allowed=std::string(argv[1])=="--session";
 const std::string ip=argv[2],stop=argv[3];if(ip!="192.168.99.100"&&ip!="192.168.99.101")return 2;
 const std::string lock=argv[4]; // Caller uses the canonical /tmp/ares-r-<arm>-servo.lock.
 double lower[6],upper[6],maximum[4];std::ifstream bounds(argv[5]);for(double&v:lower)bounds>>v;for(double&v:upper)bounds>>v;for(double&v:maximum)bounds>>v;
 if(!bounds)return 2;for(int i=0;i<6;i++)if(!std::isfinite(lower[i])||!std::isfinite(upper[i])||lower[i]>=upper[i])return 2;
 for(double v:maximum)if(!std::isfinite(v)||v<=0)return 2;
 std::signal(SIGTERM,stop_handler);std::signal(SIGINT,stop_handler);std::signal(SIGPIPE,SIG_IGN);
 int fd=open(lock.c_str(),O_CREAT|O_RDWR,0600);if(fd<0||flock(fd,LOCK_EX|LOCK_NB)){std::cerr<<"OWNER_BUSY\n";return 3;}
 const pid_t parent=getppid();JAKAZuRobot robot;bool logged=false,moving=false;std::string id="startup";double last_activity=now();
 auto guard=[&](){if(stopping||getppid()!=parent||std::ifstream(stop).good())throw std::runtime_error("STOP_REQUESTED");};
 auto limits=[&](const JointValue&q){for(int i=0;i<6;i++)if(q.jVal[i]<lower[i]||q.jVal[i]>upper[i])throw std::runtime_error("SITE_JOINT_LIMIT");};
 try{
  auto t=now();ok(robot.login_in(ip.c_str(),false),"login");logged=true;
  std::this_thread::sleep_for(std::chrono::milliseconds(500));RobotStatus warm{};ok(robot.get_robot_status(&warm),"warm status");guard();sample(robot);
  std::cout<<std::setprecision(17)<<"{\"event\":\"ready\",\"terminal\":true,\"ok\":true,\"request_id\":\"startup\",\"monotonic_s\":"<<now()<<",\"login_s\":"<<now()-t<<",\"execution_allowed\":"<<(execute_allowed?"true":"false")<<"}"<<std::endl;
  std::string buffer;
  while(true){
   guard();if(now()-last_activity>180)throw std::runtime_error("SESSION_IDLE_TIMEOUT");
   pollfd pfd{STDIN_FILENO,POLLIN,0};int ready=poll(&pfd,1,100);if(ready<0){if(stopping)guard();continue;}if(!ready)continue;
   char chunk[4096];auto count=read(STDIN_FILENO,chunk,sizeof(chunk));if(count<=0)break;buffer.append(chunk,count);if(buffer.size()>32768)throw std::runtime_error("REQUEST_TOO_LARGE");
   size_t end;
   while((end=buffer.find('\n'))!=std::string::npos){
    std::string line=buffer.substr(0,end);buffer.erase(0,end+1);std::istringstream in(line);std::string op,path;in>>op>>id;last_activity=now();guard();
    if(id.empty()||id.find_first_not_of("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_")!=std::string::npos)throw std::runtime_error("INVALID_REQUEST_ID");
    if(op=="CLOSE"){ok(robot.login_out(),"logout");logged=false;std::cout<<"{\"event\":\"closed\",\"terminal\":true,\"ok\":true,\"request_id\":"<<quote(id)<<"}"<<std::endl;close(fd);return 0;}
    if(op=="SNAPSHOT"){
     auto s=sample(robot);std::cout<<"{\"event\":\"snapshot\",\"terminal\":true,\"ok\":true,\"request_id\":"<<quote(id)<<",\"controller_ip\":"<<quote(ip)<<",\"monotonic_s\":"<<now()<<",\"actual_rad\":";joints(s.q);std::cout<<",\"tcp_mm_rad\":";pose(s.tcp);std::cout<<",\"tool_mm_rad\":";pose(s.tool);std::cout<<",\"tool_id\":"<<s.tid<<",\"in_position\":"<<(s.inpos?"true":"false")<<",\"controller_health_passed\":true}"<<std::endl;continue;
    }
    if(op!="PREPARE"&&op!="EXECUTE")throw std::runtime_error("UNKNOWN_COMMAND");in>>std::quoted(path);if(!in)throw std::runtime_error("MISSING_INPUT");
    auto r=read_request(path,maximum);auto before=sample(robot);bind(r,before);limits(before.q);
    if(op=="PREPARE"){
     JointValue goal{};ok(robot.kine_inverse(&before.q,&r.target,&goal),"IK");limits(goal);
     std::cout<<"{\"event\":\"prepared\",\"terminal\":true,\"ok\":true,\"request_id\":"<<quote(id)<<",\"motion_sent\":false,\"goal_joints_rad\":";joints(goal);std::cout<<",\"monotonic_s\":"<<now()<<"}"<<std::endl;continue;
    }
    if(!execute_allowed)throw std::runtime_error("READONLY_SESSION");limits(r.goal);guard();
    moving=true; // Also abort on ambiguous dispatch failures; never retry dispatch.
    ok(robot.linear_move(&r.target,ABS,false,r.speed,r.acc,0,nullptr,r.ori,r.ori_acc),"MoveL");double begin=now();
    std::cout<<"{\"event\":\"dispatch\",\"request_id\":"<<quote(id)<<",\"monotonic_s\":"<<begin<<",\"linear_speed_mm_s\":"<<r.speed<<",\"orientation_speed_rad_s\":"<<r.ori<<",\"orientation_acceleration_rad_s2\":"<<r.ori_acc<<"}"<<std::endl;
    int settled=0;bool started=false;const bool already=distance(before.tcp,r.target)<=.1&&maxq(before.q,r.goal)<.000873;
    while(true){
     guard();auto s=sample(robot);limits(s.q);double elapsed=now()-begin;double e=distance(s.tcp,r.target),qe=maxq(s.q,r.goal);
     if(!started&&(!s.inpos||distance(s.tcp,before.tcp)>.3||maxq(s.q,before.q)>.000873)){started=true;std::cout<<"{\"event\":\"first_motion\",\"request_id\":"<<quote(id)<<",\"monotonic_s\":"<<now()<<"}"<<std::endl;}
     settled=(started||already)&&s.inpos&&e<=3&&qe<=.000873?settled+1:0;
     std::cout<<"{\"event\":\"feedback\",\"request_id\":"<<quote(id)<<",\"monotonic_s\":"<<now()<<",\"elapsed_s\":"<<elapsed<<",\"tcp_error_mm\":"<<e<<",\"joint_error_rad\":"<<qe<<",\"actual_rad\":";joints(s.q);std::cout<<",\"tcp_mm_rad\":";pose(s.tcp);std::cout<<",\"in_position\":"<<(s.inpos?"true":"false")<<",\"completed\":"<<(settled>=3?"true":"false")<<"}"<<std::endl;
     if(settled>=3){moving=false;std::cout<<"{\"event\":\"arrival\",\"terminal\":true,\"ok\":true,\"request_id\":"<<quote(id)<<",\"monotonic_s\":"<<now()<<",\"elapsed_s\":"<<elapsed<<"}"<<std::endl;break;}
     if(!started&&!already&&elapsed>5)throw std::runtime_error("MOVEL_NEVER_STARTED");if(elapsed>180)throw std::runtime_error("ARRIVAL_TIMEOUT");
     std::this_thread::sleep_for(std::chrono::milliseconds(100));
    }
    last_activity=now();
   }
  }
  ok(robot.login_out(),"logout");close(fd);return 0;
 }catch(const std::exception&e){
  int abort_rc=0;if(logged&&moving)abort_rc=robot.motion_abort();
  std::cout<<"{\"event\":\"failure\",\"terminal\":true,\"ok\":false,\"request_id\":"<<quote(id)<<",\"error\":"<<quote(e.what())<<",\"motion_dispatched\":"<<(moving?"true":"false")<<",\"abort_rc\":"<<abort_rc<<",\"monotonic_s\":"<<now()<<"}"<<std::endl;
  if(logged)robot.login_out();close(fd);return 1;
 }
}
