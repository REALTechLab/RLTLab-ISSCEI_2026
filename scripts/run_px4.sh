#chmod +x run_px4sh
echo "Starting PX4 Autopilot with Gazebo simulation..."
#cd ~
#cd ~/px4_ws
#source /opt/ros/humble/setup.bash
#source install/setup.bash 
cd ~
cd ~/PX4-Autopilot

export PX4_GZ_MODEL_POSE="48.36,-575.63,23.28,0.0,0.0,0.0"
PX4_GZ_WORLD=55000-HAICHAU  make px4_sitl gz_x500_mono_cam_down