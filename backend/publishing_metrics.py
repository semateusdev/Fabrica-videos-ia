"""Time-limited storage for explicitly authorized YouTube observations."""
import threading
from backend.persistence import connect


def purge():
    from backend import youtube_upload_state
    youtube_upload_state.initialize()
    with connect() as db:
        db.execute("DELETE FROM publication_metric_observations WHERE julianday(measured_at) IS NULL OR julianday(measured_at)<=julianday('now','-29 days')")


class MetricsRetentionManager:
    def __init__(self):self.stop=threading.Event()
    def start(self):
        purge();self.thread=threading.Thread(target=self.run,daemon=True);self.thread.start()
    def run(self):
        while not self.stop.wait(3600):
            try:purge()
            except Exception:pass
    def close(self):self.stop.set();self.thread.join(timeout=10)
