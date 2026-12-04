#chmod +x run_code.sh
echo "Starting Flight Controller..."
cd ~
cd ~/px4_ws
source /opt/ros/humble/setup.bash
source install/setup.bash 
python3 src/prj_DroneLanding/offboard_Route_BVDN_TTHC.py
