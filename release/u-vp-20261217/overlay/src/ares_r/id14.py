"""ID14 counts objects independently of how many grasp poses Epic transmits."""
MAX_ATTEMPTS = 5
LIFT_MM = 5
RETREAT_MM = 80
RETURN_POSE = 'right/lower_center'


def layout_valid(objects, poses, rows):
    return (type(objects) is int and objects in (1, 2, 3) and type(poses) is int
            and poses == rows and poses in (1, objects))
