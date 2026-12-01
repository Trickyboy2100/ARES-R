from distutils.core import setup
from catkin_pkg.python_setup import generate_distutils_setup
setup(**generate_distutils_setup(packages=['ares_r_tray_fetch_transport'],package_dir={'':'src'}))
