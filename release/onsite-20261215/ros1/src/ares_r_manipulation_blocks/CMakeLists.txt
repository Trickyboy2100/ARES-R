cmake_minimum_required(VERSION 3.0.2)
project(ares_r_manipulation_blocks)
find_package(catkin REQUIRED COMPONENTS actionlib_msgs message_generation)
add_action_files(FILES RunBlock.action)
add_message_files(FILES BusinessFeedback.msg)
generate_messages(DEPENDENCIES actionlib_msgs)
catkin_package(CATKIN_DEPENDS actionlib_msgs message_runtime)
catkin_install_python(PROGRAMS scripts/dryer_run.py scripts/run_block.py
                      DESTINATION ${CATKIN_PACKAGE_BIN_DESTINATION})
