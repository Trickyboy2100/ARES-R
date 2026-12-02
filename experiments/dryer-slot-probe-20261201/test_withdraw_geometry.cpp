#include "integration/withdraw_geometry.hpp"
#include <iostream>
#include <iomanip>
int main(int argc,char**argv){
 if(argc!=8)return 2;
 std::array<double,3> q{std::stod(argv[1]),std::stod(argv[2]),std::stod(argv[3])};
 double up[3]={std::stod(argv[4]),std::stod(argv[5]),std::stod(argv[6])};
 auto r=rotate_about_up(q,up,std::stod(argv[7]));
 std::cout<<std::setprecision(17)<<r[0]<<' '<<r[1]<<' '<<r[2];
}
