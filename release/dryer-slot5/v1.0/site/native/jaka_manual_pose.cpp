// Shares the existing read-only health/snapshot contract; no auto-enable/resume.
#define main mirror_original_main
#include "jaka_joint_mirror.cpp"
#undef main
#include <sys/file.h>
#include <fcntl.h>
#include <unistd.h>
int main(int argc,char**argv){
 if(argc!=5)return 2;
 std::string mode=argv[1],ip=argv[2];bool execute=mode=="execute";
 if((mode!="prepare"&&!execute)||(ip!="192.168.99.100"&&ip!="192.168.99.101"))return 2;
 std::signal(SIGTERM,request_stop);std::signal(SIGINT,request_stop);
 JointValue expected{},goal{},actual{};CartesianPose target{},tool{};int tid;double speed,acc;std::string motion;
 std::ifstream f(argv[3]);for(double&v:expected.jVal)f>>v;f>>tid;
 double bind_tool[6];for(double&v:bind_tool)f>>v;
 f>>target.tran.x>>target.tran.y>>target.tran.z>>target.rpy.rx>>target.rpy.ry>>target.rpy.rz;
 f>>motion>>speed>>acc;for(double&v:goal.jVal)f>>v;
 if(!f||(motion!="MoveJ"&&motion!="MoveL")||!std::isfinite(speed)||!std::isfinite(acc)||speed<=0||acc<=0)return 2;
 if((motion=="MoveJ"&&(speed>.2||acc>.2))||(motion=="MoveL"&&(speed>100||acc>200)))return 2;
 std::string lock=std::string("/tmp/ares-r-")+(ip=="192.168.99.100"?"left":"right")+"-servo.lock";
 int fd=open(lock.c_str(),O_CREAT|O_RDWR,0600);if(fd<0||flock(fd,LOCK_EX|LOCK_NB))return 3;
 const pid_t parent=getppid();JAKAZuRobot robot;bool sent=false,logged=false;
 try{
  check(robot.login_in(ip.c_str(),false),"login");logged=true;std::this_thread::sleep_for(std::chrono::milliseconds(500));RobotStatus warm{};check(robot.get_robot_status(&warm),"warm status");healthy(robot);
  int user=0;check(robot.get_user_frame_id(&user),"user frame");if(user!=0)throw std::runtime_error("USER_FRAME_MUST_BE_BASE_ZERO");
  check(robot.get_actual_joint_position(&actual),"actual joints");int toolid;check(robot.get_tool_id(&toolid),"tool id");check(robot.get_tool_data(toolid,&tool),"tool data");
  if(toolid!=tid)throw std::runtime_error("TOOL_CHANGED");double toolv[]={tool.tran.x,tool.tran.y,tool.tran.z,tool.rpy.rx,tool.rpy.ry,tool.rpy.rz};
  for(int j=0;j<6;j++){if(!std::isfinite(expected.jVal[j])||!std::isfinite(bind_tool[j])||std::abs(toolv[j]-bind_tool[j])>1e-4)throw std::runtime_error("TOOL_BINDING_INVALID");if(std::abs(actual.jVal[j]-expected.jVal[j])>.000349066)throw std::runtime_error("START_CHANGED");}
  double posev[]={target.tran.x,target.tran.y,target.tran.z,target.rpy.rx,target.rpy.ry,target.rpy.rz};for(double v:posev)if(!std::isfinite(v))throw std::runtime_error("NONFINITE_TARGET");
  if(!execute){check(robot.kine_inverse(&actual,&target,&goal),"controller IK");std::cout<<std::setprecision(17)<<"{\"goal_joints_rad\":[";for(int j=0;j<6;j++)std::cout<<(j?",":"")<<goal.jVal[j];std::cout<<"],\"motion_sent\":false}"<<std::endl;}
  else{
   for(double v:goal.jVal)if(!std::isfinite(v))throw std::runtime_error("NONFINITE_JOINT_TARGET");
   if(stop_requested||std::ifstream(argv[4]).good())throw std::runtime_error("STOP_REQUESTED");
   if(motion=="MoveJ")check(robot.joint_move(&goal,ABS,false,speed,acc),"MoveJ");else check(robot.linear_move(&target,ABS,false,speed,acc,0,nullptr,.2,.2),"MoveL");sent=true;
   auto begin=std::chrono::steady_clock::now();int settled=0;
   while(true){healthy(robot);if(getppid()!=parent||stop_requested||std::ifstream(argv[4]).good())throw std::runtime_error("STOP_REQUESTED");
    CartesianPose tcp{};check(robot.get_actual_tcp_position(&tcp),"actual TCP");check(robot.get_actual_joint_position(&actual),"actual joints");BOOL inpos=false;check(robot.is_in_pos(&inpos),"in position");
    double error=std::sqrt(std::pow(tcp.tran.x-target.tran.x,2)+std::pow(tcp.tran.y-target.tran.y,2)+std::pow(tcp.tran.z-target.tran.z,2));double qe=0;for(int j=0;j<6;j++)qe=std::max(qe,std::abs(actual.jVal[j]-goal.jVal[j]));
    settled=inpos&&error<=3&&qe<=.000873?settled+1:0;
    std::cout<<std::setprecision(16)<<"{\"event\":\"feedback\",\"tcp_error_mm\":"<<error<<",\"joint_error_rad\":"<<qe<<",\"completed\":"<<(settled>=3?"true":"false")<<"}"<<std::endl;
    if(settled>=3)break;if(std::chrono::duration<double>(std::chrono::steady_clock::now()-begin).count()>180)throw std::runtime_error("ARRIVAL_TIMEOUT");std::this_thread::sleep_for(std::chrono::milliseconds(100));
   }
  }
  check(robot.login_out(),"logout");close(fd);return 0;
 }catch(const std::exception&e){if(logged&&sent)robot.motion_abort();if(logged)robot.login_out();std::cerr<<e.what()<<std::endl;close(fd);return 1;}
}
