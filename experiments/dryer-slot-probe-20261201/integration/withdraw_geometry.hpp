#pragma once
#include <array>
#include <cmath>
#include <algorithm>
#include <stdexcept>
// RPY is extrinsic XYZ (Rz*Ry*Rx). Rotate around BODY-up expressed in arm base.
inline std::array<double,3> rotate_about_up(const std::array<double,3>& q,
                                          const double up[3], double angle) {
    const double sx=sin(q[0]),cx=cos(q[0]),sy=sin(q[1]),cy=cos(q[1]),sz=sin(q[2]),cz=cos(q[2]);
    const double r[3][3]={{cz*cy,cz*sy*sx-sz*cx,cz*sy*cx+sz*sx},
                          {sz*cy,sz*sy*sx+cz*cx,sz*sy*cx-cz*sx},
                          {-sy,cy*sx,cy*cx}};
    const double norm=sqrt(up[0]*up[0]+up[1]*up[1]+up[2]*up[2]);
    if(!std::isfinite(norm)||fabs(norm-1)>1e-6)throw std::runtime_error("INVALID_BODY_UP");
    const double x=up[0],y=up[1],z=up[2],c=cos(angle),s=sin(angle),v=1-c;
    const double a[3][3]={{c+x*x*v,x*y*v-z*s,x*z*v+y*s},
                          {y*x*v+z*s,c+y*y*v,y*z*v-x*s},
                          {z*x*v-y*s,z*y*v+x*s,c+z*z*v}};
    double t[3][3]{};
    for(int i=0;i<3;++i)for(int j=0;j<3;++j)for(int k=0;k<3;++k)t[i][j]+=a[i][k]*r[k][j];
    double pitch=asin(std::max(-1.,std::min(1.,-t[2][0])));
    if(fabs(cos(pitch))<1e-8)return {atan2(-t[1][2],t[1][1]),pitch,0};
    return {atan2(t[2][1],t[2][2]),pitch,atan2(t[1][0],t[0][0])};
}
