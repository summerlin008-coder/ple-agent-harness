"""Official PLE WebSocket server entrypoint served on $PORT."""

import taskbridge
from ple_checkable.ple_container_adapter import solve_container_task

if __name__ == "__main__":
    taskbridge.run(solve_container_task)
