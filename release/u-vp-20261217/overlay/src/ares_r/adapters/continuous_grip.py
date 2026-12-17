"""EG2-4X2. A single device-side sustained grasp, no flash or shared mode writes."""
import struct
import time

from .serial_gripper import SerialGripper

# A brush has no verified force profile. Its recorded speed and threshold
# are for rehearsal only and must never silently inherit a concrete setting.
PROFILES = {
    **{('RU0F'+str(n),'u_close'): ('right','whole',500,1000) for n in range(4)},
    ('RU0F0-02','u_close'): ('right','whole',500,1000),
    ('RV0F0','right_grasp'): ('right','half',500,1000),
    ('RV0F0','left_grasp'): ('left','half',500,1000),
    ('RW0P0','receive'): ('right','half',500,1000),
    ('RW0P0','brush_pick1'): ('right','brush',500,None),
    ('RW0P0','brush_pick2'): ('right','brush',500,None),
}


def grip_plan(code):
    return {step:dict(arm=side,item=item,mode="CONTINUOUS",command="0x18",
                      speed_raw=speed,threshold_raw=threshold,
                      needs_force_calibration=threshold is None)
            for (block,step),(side,item,speed,threshold) in PROFILES.items() if block==code}


class ContinuousGripper(SerialGripper):
    def telemetry(self):
        # Read 61..65 in one Modbus transaction, never change the drive mode.
        data=struct.pack(">BBHH", self.device_id,3,61,5)
        reply=self._exchange(data+self._modbus_crc(data),15,write_timeout=1.0,exclusive=True)
        if (len(reply)!=15 or reply[:3]!=bytes((self.device_id,3,10))
                or reply[-2:]!=self._modbus_crc(reply[:-2])):
            raise RuntimeError('UVW_TELEMETRY_CRC_OR_HEADER')
        raw,current,temp,fault,status=struct.unpack('>5H',reply[3:-2])
        return dict(arm=self.name,at_unix=time.time(),opening_wire_raw=raw,
                    actual_raw=0 if raw==65535 and self.min_position==0 else raw,
                    current_raw=current,temperature_c=temp,fault_code=fault,
                    status_code=status,frame_hex=reply.hex())

    @staticmethod
    def check(sample):
        if sample['fault_code']:
            raise RuntimeError('UVW_GRIPPER_FAULT 0x%04X' % sample['fault_code'])
        if not (0<=sample['temperature_c']<=100 and 0<=sample['current_raw']<=2000
                and 0<=sample['actual_raw']<=1000 and 1<=sample['status_code']<=6):
            raise RuntimeError('UVW_TELEMETRY_INVALID')

    def continuous_catch(self, speed, threshold):
        if (type(speed) is not int or type(threshold) is not int
                or not 10<=speed<=1000 or not 100<=threshold<=1000
                or not 1<=self.device_id<=254 or self.baudrate!=115200):
            raise ValueError("UVW_CATCH_PARAMETERS")
        frame=self._frame(0x18,struct.pack('<HH',speed,threshold))
        # One command only. Timeout is an unknown outcome, never a reason to resend.
        reply=self._exchange(frame,7,write_timeout=1.0,exclusive=True)
        data=bytes((self.device_id,2,0x18,1))
        if reply!=b'\xee\x16'+data+bytes((self._checksum(data),)):
            raise RuntimeError('UVW_CATCH_ACK_INVALID '+reply.hex())
        return dict(mode='CONTINUOUS',speed_raw=speed,threshold_raw=threshold,
                    frame_hex=frame.hex(),ack_hex=reply.hex(),acknowledged=True)


def grasp_step(device,code,key,*,brush_threshold=None):
    spec=grip_plan(code).get(key)
    if not spec or device.name!=spec['arm']:
        raise ValueError('UVW_GRASP_PROFILE_UNAVAILABLE')
    if spec['needs_force_calibration']:
        if type(brush_threshold) is not int or not 100<=brush_threshold<=1000:
            raise ValueError('UVW_BRUSH_FORCE_REQUIRED')
        return device.continuous_catch(spec['speed_raw'],brush_threshold)
    if brush_threshold is not None:
        raise ValueError('UVW_UNEXPECTED_FORCE_OVERRIDE')
    return device.continuous_catch(spec['speed_raw'],spec['threshold_raw'])

