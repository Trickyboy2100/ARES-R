// Share the site's native readback, controller-health checks and lock convention.
#define main site_session_main
#include "../../native/jaka_motion_session.cpp"
#undef main

#include <vector>

int main(int argc, char** argv) {
    if (argc != 2) return 2;
    std::ifstream in(argv[1]);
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
    int fd=open("/tmp/ares-r-right-servo.lock",O_CREAT|O_RDWR,0600);
    if(fd<0 || flock(fd,LOCK_EX|LOCK_NB)) return 3;
    std::signal(SIGTERM,stop_handler); std::signal(SIGINT,stop_handler);
    auto parent=getppid();
    JAKAZuRobot robot;
    bool logged=false, moving=false, servo_on=false;
    try {
        ok(robot.login_in("192.168.99.101",false),"login");
        logged=true;
        auto guard=[&] {
            if(stopping || parent!=getppid()) throw std::runtime_error("STOP");
            auto s=sample(robot);
            if(s.tid!=3) throw std::runtime_error("TCP3_REQUIRED");
            for(int i=0;i<6;++i)
                if(s.q.jVal[i]<lo[i] || s.q.jVal[i]>hi[i]) throw std::runtime_error("JOINT_LIMIT");
            return s;
        };
        auto start=guard();
        if(!start.inpos || distance(start.tcp,grasp)>3) throw std::runtime_error("GRASP_START_CHANGED");
        auto point=[&](double h,double b) {
            auto p=start.tcp;
            p.tran.x+=h*up[0]+b*back[0]; p.tran.y+=h*up[1]+b*back[1]; p.tran.z+=h*up[2]+b*back[2];
            return p;
        };
        // 固定轨迹：抓取点 -> 上配置高度 -> 后撤100mm，两段直线，servo 关节空间执行。
        CartesianPose end=point(height_mm,100);
        std::vector<JointValue> path;
        JointValue seed=start.q;
        auto append=[&](const CartesianPose& p){
            JointValue goal{};
            ok(robot.kine_inverse(&seed,&p,&goal),"IK");
            for(int i=0;i<6;++i)
                if(goal.jVal[i]<lo[i] || goal.jVal[i]>hi[i]) throw std::runtime_error("JOINT_LIMIT_IK");
            path.push_back(goal);seed=goal;
        };
        for(int i=1,n=std::ceil(height_mm/2);i<=n;++i) append(point(height_mm*i/n,0));   // 上配置高度
        for(double b=2;b<=100+1e-9;b+=2) append(point(height_mm,b)); // 后撤100mm
        guard();
        ok(robot.servo_move_enable(true),"servo enable"); servo_on=true; moving=true;
        auto deadline=Clock::now();
        for(size_t i=0;i<path.size();++i){
            std::this_thread::sleep_until(deadline);
            if(stopping || parent!=getppid()) throw std::runtime_error("STOP");
            if(i%5==0) guard();
            JointValue target=path[i];
            ok(robot.servo_j(&target,ABS,10),"servo_j");
            deadline+=std::chrono::milliseconds(80);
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
