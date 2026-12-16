// Share the site's native readback, controller-health checks and lock convention.
#define main site_session_main
#include "jaka_motion_session.cpp"
#undef main

#include <vector>
#include <cstdlib>
#include <functional>
#include "withdraw_geometry.hpp"
#include <Eigen/Geometry>

int main(int argc, char** argv) {
    const bool plan_only=argc>=3 && std::string(argv[2])=="--plan-only";
    if(argc!=2 && !(plan_only && (argc==3 || argc==4)))return 2;
    std::ifstream in(argv[1]);
    std::string signature, arm, ip;
    int tool_id = 0;
    double tool_pose[6];
    if (!(in >> signature >> arm >> ip >> tool_id) || signature != "DRYER_TCP_PLAN_V2" ||
        arm != "right" || ip != "192.168.99.101" || tool_id < 1 || tool_id > 15) {
        std::cerr << "DRYER_NATIVE_CONTRACT_INVALID" << std::endl;
        return 2;
    }
    for (double &value : tool_pose)
        if (!(in >> value) || !std::isfinite(value)) return 2;
    CartesianPose grasp{};
    double up[3], back[3], lo[6], hi[6];
    in >> grasp.tran.x >> grasp.tran.y >> grasp.tran.z;
    for (auto& v : up) in >> v;
    for (auto& v : back) in >> v;
    for (auto& v : lo) in >> v;
    for (auto& v : hi) in >> v;
    double height_mm = 0;
    in >> height_mm;
    if (!in || !std::isfinite(height_mm) || height_mm <= 0) return 2;
    CartesianPose lower{}; double lower_speed=0;
    in >> lower.tran.x >> lower.tran.y >> lower.tran.z >> lower.rpy.rx >> lower.rpy.ry >> lower.rpy.rz >> lower_speed;
    double lower_values[]={lower.tran.x,lower.tran.y,lower.tran.z,lower.rpy.rx,lower.rpy.ry,lower.rpy.rz,lower_speed};
    if(!in || lower_speed<=0 || lower_speed>100)return 2;
    for(double v:lower_values)if(!std::isfinite(v))return 2;
    bool specialized=false; double extra[3]={0,0,0},yaw_delta=0;std::string marker;
    const auto to_quat=[](const auto& rpy) {
        return Eigen::Quaterniond(Eigen::AngleAxisd(rpy.rz,Eigen::Vector3d::UnitZ()) *
            Eigen::AngleAxisd(rpy.ry,Eigen::Vector3d::UnitY()) *
            Eigen::AngleAxisd(rpy.rx,Eigen::Vector3d::UnitX()));
    };
    CartesianPose transit{};
    bool fixed_transit=false, reverse_transit=false;
    if(in>>marker){
        if(marker=="FIXED_TRANSIT_V2" || marker=="FIXED_TRANSIT_REVERSE_V3"){
            reverse_transit=marker=="FIXED_TRANSIT_REVERSE_V3";
            in>>transit.tran.x>>transit.tran.y>>transit.tran.z>>transit.rpy.rx>>transit.rpy.ry>>transit.rpy.rz;
            if(!in) return 2;
            for(double v:{transit.tran.x,transit.tran.y,transit.tran.z,transit.rpy.rx,transit.rpy.ry,transit.rpy.rz})
                if(!std::isfinite(v)) return 2;
            std::string trailing;if(in>>trailing)return 2;
            fixed_transit=true; specialized=true;
        }else{
        if(marker!="SPECIALIZATION_V1")return 2;
        for(auto& v:extra)in>>v;in>>yaw_delta;
        if(!in||!std::isfinite(yaw_delta)||fabs(yaw_delta)>std::acos(-1.))return 2;
        double length=0;for(double v:extra){if(!std::isfinite(v))return 2;length+=v*v;}
        if(fabs(sqrt(length)-100)>1e-5)return 2;
        std::string trailing;if(in>>trailing)return 2;
        specialized=true;
        }
    }
    for (int j=0; j<6; ++j)
        if (!std::isfinite(lo[j]) || !std::isfinite(hi[j]) || lo[j]>=hi[j]) return 2;
    const auto unit = [](const double* axis) {
        const double length = Eigen::Map<const Eigen::Vector3d>(axis).norm();
        return std::isfinite(length) && std::abs(length-1)<1e-6;
    };
    if (!unit(up) || !unit(back)) return 2;
    // The sibling job snapshot is written before the first command.
    const std::string file_name(argv[1]);
    const auto slash=file_name.find_last_of('/');
    if(slash==std::string::npos)return 2;
    std::ifstream speed_file(file_name.substr(0,slash)+"/../native-speed.txt");
    std::string line;
    const char *frozen=std::getenv("ARES_SPEED_V2_NATIVE");
    if(!frozen || !std::getline(speed_file,line) || line!=frozen || speed_file.peek()!=EOF){
        std::cerr<<"BLOCK_SPEED_V2_BINDING_CHANGED"<<std::endl;
        return 2;
    }
    std::istringstream rates(line);
    std::string version, extra_field;
    int lift_ticks=0,exit_ticks=0;
    double requested=0,turn_rate=0;
    double accel,omega,alpha;
    if(!(rates>>version>>lift_ticks>>exit_ticks>>turn_rate>>requested>>accel>>omega>>alpha)
       || version!="BLOCK_SPEED_V2" || (rates>>extra_field)
       || lift_ticks<10 || exit_ticks<10 || lift_ticks>16 || exit_ticks>16
       || !(turn_rate>=.1 && turn_rate<=.2) || !(requested>0 && requested<=lower_speed && accel>0 && accel<=100
            && omega>0 && omega<=0.2 && alpha>0 && alpha<=0.2))return 2;
    lower_speed=requested;
    std::cout<<"BLOCK_SPEED_V2 lift_ticks="<<lift_ticks<<" exit_ticks="<<exit_ticks
             <<" return_mm_s="<<requested<<" acc="<<accel<<" omega="<<omega<<" alpha="<<alpha<<std::endl;
    int fd=open("/tmp/ares-r-right-servo.lock",O_CREAT|O_RDWR,0600);
    if(fd<0 || flock(fd,LOCK_EX|LOCK_NB)) return 3;
    std::signal(SIGTERM,stop_handler); std::signal(SIGINT,stop_handler);
    auto parent=getppid();
    JAKAZuRobot robot;
    bool logged=false, moving=false, servo_on=false;
    try {
        ok(robot.login_in(ip.c_str(),false),"login");
        logged=true;
        auto guard=[&] {
            const char* stop_path=std::getenv("ARES_R_ABORT_FILE");
            if(stopping || parent!=getppid() || (stop_path && std::ifstream(stop_path).good())) throw std::runtime_error("STOP");
            auto s=sample(robot);
            if (s.tid != tool_id) throw std::runtime_error("WITHDRAW_TOOL_CHANGED expected=" +
                std::to_string(tool_id) + " actual=" + std::to_string(s.tid));
            const Eigen::Vector3d actual(s.tool.tran.x, s.tool.tran.y, s.tool.tran.z);
            const Eigen::Vector3d expected(tool_pose[0], tool_pose[1], tool_pose[2]);
            CartesianPose desired{};
            desired.rpy.rx=tool_pose[3];
            desired.rpy.ry=tool_pose[4];
            desired.rpy.rz=tool_pose[5];
            if ((actual-expected).norm() > .001 ||
                to_quat(s.tool.rpy).angularDistance(to_quat(desired.rpy)) > 1e-5)
                throw std::runtime_error("WITHDRAW_TOOL_GEOMETRY_CHANGED");
            for(int i=0;i<6;++i)
                if(s.q.jVal[i]<lo[i] || s.q.jVal[i]>hi[i]) throw std::runtime_error("JOINT_LIMIT");
            return s;
        };
        auto start=guard();
        if(plan_only && argc==4){
            // Frozen starting state is accepted for no-motion replay only.
            std::ifstream frozen(argv[3]);
            for(auto&v:start.q.jVal)frozen>>v;
            frozen>>start.tcp.tran.x>>start.tcp.tran.y>>start.tcp.tran.z>>start.tcp.rpy.rx>>start.tcp.rpy.ry>>start.tcp.rpy.rz;
            double tool[6];for(double&v:tool)frozen>>v;
            if(!frozen)throw std::runtime_error("INVALID_FROZEN_START");
            double live[]={start.tool.tran.x,start.tool.tran.y,start.tool.tran.z,start.tool.rpy.rx,start.tool.rpy.ry,start.tool.rpy.rz};
            for(int i=0;i<6;++i)if(!std::isfinite(tool[i])||fabs(tool[i]-live[i])>1e-6)throw std::runtime_error("FROZEN_TOOL_CHANGED");
            for(double v:start.q.jVal)if(!std::isfinite(v))throw std::runtime_error("NONFINITE_FROZEN_JOINTS");
            double xyzrpy[]={start.tcp.tran.x,start.tcp.tran.y,start.tcp.tran.z,start.tcp.rpy.rx,start.tcp.rpy.ry,start.tcp.rpy.rz};
            for(double v:xyzrpy)if(!std::isfinite(v))throw std::runtime_error("NONFINITE_FROZEN_TCP");
            start.inpos=true;
        }
        if(!start.inpos || distance(start.tcp,grasp)>3) throw std::runtime_error("GRASP_START_CHANGED");
        const auto initial_quat=to_quat(start.tcp.rpy);
        const auto transit_quat=to_quat(transit.rpy);
        const Eigen::Vector3d lift_pos=Eigen::Vector3d(start.tcp.tran.x,start.tcp.tran.y,start.tcp.tran.z)
                           +(reverse_transit?0.0:height_mm)*Eigen::Vector3d(up[0],up[1],up[2]);
        const Eigen::Vector3d transit_pos(transit.tran.x,transit.tran.y,transit.tran.z);
        auto point=[&](double h,double b) {
            auto p=start.tcp;
            p.tran.x+=h*up[0]+b*back[0]; p.tran.y+=h*up[1]+b*back[1]; p.tran.z+=h*up[2]+b*back[2];
            if(fixed_transit && b>0){
                if(b>=100) return transit;
                const double f=b/100;
                const Eigen::Vector3d xyz=lift_pos+f*(transit_pos-lift_pos);
                const Eigen::Matrix3d rot=initial_quat.slerp(f,transit_quat).toRotationMatrix();
                p.tran.x=xyz.x();p.tran.y=xyz.y();p.tran.z=xyz.z();
                p.rpy.rx=atan2(rot(2,1),rot(2,2));
                p.rpy.ry=atan2(-rot(2,0),hypot(rot(2,1),rot(2,2)));
                p.rpy.rz=atan2(rot(1,0),rot(0,0));
            }else if(specialized && b>0){
                const double f=b/100;
                p.tran.x+=f*extra[0];p.tran.y+=f*extra[1];p.tran.z+=f*extra[2];
                auto r=rotate_about_up({start.tcp.rpy.rx,start.tcp.rpy.ry,start.tcp.rpy.rz},up,yaw_delta*f);
                p.rpy.rx=r[0];p.rpy.ry=r[1];p.rpy.rz=r[2];
            }
            return p;
        };
        // 固定轨迹：抓取点 -> 上配置高度 -> 后撤100mm，两段直线，servo 关节空间执行。
        CartesianPose end=point(height_mm,100);
        std::vector<JointValue> path;
        JointValue seed=start.q;
        double last_h=0,last_b=0,max_step=0;int subdivisions=0;
        const double step_limit=1.5*std::acos(-1.)/180;
        auto solve=[&](const CartesianPose& p){
            JointValue goal{};ok(robot.kine_inverse(&seed,&p,&goal),"IK");
            for(int i=0;i<6;++i){
                if(!std::isfinite(goal.jVal[i]))throw std::runtime_error("NONFINITE_IK");
                if(goal.jVal[i]<lo[i]||goal.jVal[i]>hi[i])throw std::runtime_error("JOINT_LIMIT_IK");
            }
            return goal;
        };
        auto accept=[&](const JointValue& goal,double h,double b){
            max_step=std::max(max_step,maxq(seed,goal));
            path.push_back(goal);seed=goal;last_h=h;last_b=b;
            if(plan_only){std::cout<<std::setprecision(17)<<"PLAN_POINT h_mm="<<h<<" back_mm="<<b<<" q=";joints(goal);std::cout<<std::endl;}
        };
        std::function<void(double,double,int)> append;
        append=[&](double h,double b,int depth){
            if(stopping||parent!=getppid())throw std::runtime_error("STOP");
            const char* stop_path=std::getenv("ARES_R_ABORT_FILE");
            if(stop_path&&std::ifstream(stop_path).good())throw std::runtime_error("STOP");
            const auto goal=solve(point(h,b));
            const double delta=maxq(seed,goal);
            if(specialized && delta>step_limit){
                if(depth>=10 || path.size()>=4096){
                    int joint=0;for(int j=1;j<6;++j)if(fabs(seed.jVal[j]-goal.jVal[j])>fabs(seed.jVal[joint]-goal.jVal[joint]))joint=j;
                    throw std::runtime_error("SPECIALIZED_IK_CONTINUITY_UNRESOLVED point="+std::to_string(path.size())+
                        " joint=J"+std::to_string(joint+1)+" delta_deg="+std::to_string(delta*180/std::acos(-1.))+
                        " h_mm="+std::to_string(h)+" back_mm="+std::to_string(b));
                }
                ++subdivisions;
                const double mid_h=(last_h+h)/2,mid_b=(last_b+b)/2;
                append(mid_h,mid_b,depth+1);append(h,b,depth+1);
            }else accept(goal,h,b);
        };
        if(!reverse_transit) for(int i=1,n=std::ceil(height_mm/2);i<=n;++i)append(height_mm*i/n,0,0);
        const size_t lift_count = path.size();
        if(specialized){
            double length=0;for(int i=0;i<3;++i)length+=std::pow(100*back[i]+extra[i],2);
            const auto travel=fixed_transit?(transit_pos-lift_pos).norm():sqrt(length);
            const auto turn=fixed_transit?initial_quat.angularDistance(transit_quat):fabs(yaw_delta);
            const int n=std::max(1,std::max((int)std::ceil(travel/2),(int)std::ceil(turn/(turn_rate*.08))));
            for(int i=1;i<=n;++i)append(reverse_transit?0:height_mm,100.*i/n,0);
        }else{
            for(double b=2;b<=100+1e-9;b+=2)append(height_mm,b,0);
        }
        std::cout<<std::setprecision(17)<<"IK_PATH_READY points="<<path.size()<<" subdivisions="<<subdivisions
                 <<" max_joint_step_deg="<<max_step*180/std::acos(-1.)<<" nominal_send_s="<<(.008*(lift_count*lift_ticks+(path.size()-lift_count)*exit_ticks))<<std::endl;
        if(plan_only){ok(robot.login_out(),"logout");logged=false;std::cout<<"PLAN_ONLY_NO_MOTION"<<std::endl;return 0;}
        const auto ready = guard();
        if (!ready.inpos || maxq(ready.q, start.q) > .000873 || distance(ready.tcp, start.tcp) > 3)
            throw std::runtime_error("WITHDRAW_START_CHANGED_AFTER_IK");
        ok(robot.servo_move_enable(true),"servo enable"); servo_on=true; moving=true;
        std::cout<<"WITHDRAW_FIRST_SERVO monotonic_s="<<std::setprecision(17)<<now()<<std::endl;
        auto deadline=Clock::now();
        for(size_t i=0;i<path.size();++i){
            std::this_thread::sleep_until(deadline);
            const char* stop_path=std::getenv("ARES_R_ABORT_FILE");
            if(stopping || parent!=getppid() || (stop_path && std::ifstream(stop_path).good())) throw std::runtime_error("STOP");
            if (i % 5 == 0 || (lift_count && i == lift_count)) {
                const auto measured = guard();
                // Observe the last lift setpoint before sending the first retreat point.
                // A lagging sample must never be treated as a completed lift.
                if (lift_count && i == lift_count) {
                    const auto lift = point(height_mm, 0);
                    const double error_mm = distance(measured.tcp, lift);
                    const double error_rad = maxq(measured.q, path[i - 1]);
                    const char* owner = std::getenv("ARES_DRYER_PLAN_ID");
                    std::cout << "DRYER_LIFT_READBACK arm=right plan_id=" << (owner ? owner : "unknown")
                              << " monotonic_s=" << now() << " height_mm=" << height_mm
                              << " target_mm=" << lift.tran.x << "," << lift.tran.y << "," << lift.tran.z
                              << " actual_mm=" << measured.tcp.tran.x << "," << measured.tcp.tran.y << "," << measured.tcp.tran.z
                              << " tcp_error_mm=" << error_mm << " joint_error_rad=" << error_rad
                              << " matched=" << (error_mm <= 3 && error_rad <= .000873) << std::endl;
                }
            }
            JointValue target=path[i];
            const int ticks=i<lift_count?lift_ticks:exit_ticks;
            ok(robot.servo_j(&target,ABS,ticks),"servo_j");
            deadline+=std::chrono::milliseconds(8*ticks);
        }
        std::this_thread::sleep_until(deadline);
        // Keep the final setpoint active until the controller catches up.
        int converged=0;
        auto hold_deadline=now()+5;
        auto final_target=path.back();
        while(now()<hold_deadline){
            auto tick=Clock::now();
            auto s=guard();
            double position_error=distance(s.tcp,end);
            double joint_error=maxq(s.q,final_target);
            std::cout<<"ENDPOINT_HOLD tcp_error_mm="<<position_error
                     <<" joint_error_rad="<<joint_error<<std::endl;
            if(joint_error>1.5*std::acos(-1.)/180)
                throw std::runtime_error("ENDPOINT_TRACKING_ERROR");
            converged=(position_error<=3 && joint_error<=.000873)?converged+1:0;
            if(converged>=3)break;
            ok(robot.servo_j(&final_target,ABS,10),"servo endpoint hold");
            std::this_thread::sleep_until(tick+std::chrono::milliseconds(80));
        }
        if(converged<3)throw std::runtime_error("ENDPOINT_DID_NOT_CONVERGE");
        ok(robot.servo_move_enable(false),"servo disable"); servo_on=false;
        int settled=0; auto settle_deadline=now()+5;
        while(now()<settle_deadline){
            auto s=guard();
            std::cout<<"ARRIVAL tcp_error_mm="<<distance(s.tcp,end)
                     <<" in_position="<<s.inpos<<std::endl;
            settled=(s.inpos && distance(s.tcp,end)<=3 && maxq(s.q,final_target)<=.000873)?settled+1:0;
            if(settled==3){moving=false; break;}
            std::this_thread::sleep_for(std::chrono::milliseconds(80));
        }
        if(moving) throw std::runtime_error("WITHDRAW_ARRIVAL_TIMEOUT");
        const auto arrived = guard();
        const char* plan = std::getenv("ARES_DRYER_PLAN_ID");
        std::cout << "DRYER_ARRIVAL arm=right plan_id=" << (plan ? plan : "unknown")
                  << " phase=" << (reverse_transit ? "TRANSIT_ABOVE" : "LIFT_AND_WITHDRAW")
                  << " monotonic_s=" << now()
                  << " target_mm=" << end.tran.x << "," << end.tran.y << "," << end.tran.z
                  << " actual_mm=" << arrived.tcp.tran.x << "," << arrived.tcp.tran.y << "," << arrived.tcp.tran.z
                  << std::endl;
        if(reverse_transit){
            std::cout<<"SLOT2_ABOVE_ARRIVED"<<std::endl;
            ok(robot.login_out(),"logout");logged=false;return 0;
        }
        const double withdraw_arrived=now();
        auto lower_start=guard();
        JointValue lower_goal{};
        ok(robot.kine_inverse(&lower_start.q,&lower,&lower_goal),"lower_center IK");
        for(int j=0;j<6;++j)if(!std::isfinite(lower_goal.jVal[j]) || lower_goal.jVal[j]<lo[j] || lower_goal.jVal[j]>hi[j])throw std::runtime_error("LOWER_CENTER_JOINT_LIMIT");
        guard();moving=true;
        ok(robot.linear_move(&lower,ABS,false,lower_speed,accel,0,nullptr,omega,alpha),"lower_center MoveL");
        const double lower_dispatched=now();
        std::cout<<"LOWER_CENTER_DISPATCH gap_s="<<lower_dispatched-withdraw_arrived<<std::endl;
        int lower_settled=0;bool lower_started=false;
        const bool already=distance(lower_start.tcp,lower)<=.1 && maxq(lower_start.q,lower_goal)<.000873;
        while(now()-lower_dispatched<180){
            auto s=guard();
            lower_started=lower_started || !s.inpos || distance(s.tcp,lower_start.tcp)>.3 || maxq(s.q,lower_start.q)>.000873;
            const double error=distance(s.tcp,lower),qerror=maxq(s.q,lower_goal);
            lower_settled=(lower_started||already)&&s.inpos&&error<=3&&qerror<=.000873?lower_settled+1:0;
            std::cout<<"LOWER_CENTER_FEEDBACK tcp_error_mm="<<error<<" joint_error_rad="<<qerror<<" in_position="<<s.inpos<<std::endl;
            if(lower_settled>=3){moving=false;break;}
            if(!lower_started&&!already&&now()-lower_dispatched>5)throw std::runtime_error("LOWER_CENTER_NEVER_STARTED");
            std::this_thread::sleep_for(std::chrono::milliseconds(100));
        }
        if(moving)throw std::runtime_error("LOWER_CENTER_ARRIVAL_TIMEOUT");
        std::cout<<"LOWER_CENTER_ARRIVED gap_s="<<lower_dispatched-withdraw_arrived<<std::endl;
        ok(robot.login_out(),"logout"); logged=false;
        return 0;
    } catch(const std::exception& e) {
        if(moving) robot.motion_abort();
        if(servo_on) robot.servo_move_enable(false);
        if(logged) robot.login_out();
        std::cerr<<e.what()<<std::endl;
        return 1;
    }
}
