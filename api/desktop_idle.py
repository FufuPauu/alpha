"""Opt-in idle lifetime for a manually opened desktop viewer, not cloud jobs."""
import os,time
from threading import Event,Lock,Thread

class DesktopActivity:
    def __init__(self,seconds=180,clock=time.monotonic):
        self.seconds=seconds;self.clock=clock;self.last=clock();self.active=0;self.lock=Lock()
    def enter(self,path):
        with self.lock:
            self.active+=1
            if path!='/health':self.last=self.clock()
    def leave(self):
        with self.lock:self.active=max(0,self.active-1)
    def expired(self,busy=False):
        with self.lock:return not busy and self.active==0 and self.clock()-self.last>=self.seconds

def start(activity,busy):
    stop=Event()
    if not os.environ.get('FINDING_ALPHAS_DESKTOP_IDLE_SECONDS') or os.environ.get('PYTEST_CURRENT_TEST'):return stop
    def watch():
        while not stop.wait(10):
            try:
                if activity.expired(busy=busy()):os._exit(0)
            except Exception:pass # uncertain workload is never grounds for terminating it
    Thread(target=watch,name='desktop-idle-exit',daemon=True).start()
    return stop
