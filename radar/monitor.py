"""Monitor only a user-selected local import file; does not poll marketplace pages."""
from pathlib import Path
import time
from .imports import read_file,file_digest,import_items
from .model import now


class LocalMonitor:
    def __init__(self,store):
        self.store=store
        self.next_run={}
        self.errors={}
        self.hashes={}
        self.paused=False

    def run_task(self,task,force=False):
        key=task['id']
        if self.paused or not task.get('enabled',True):
            return None
        if not force and time.monotonic()<self.next_run.get(key,0):
            return None
        interval=max(60,int(task.get('frequency',300)))
        self.next_run[key]=time.monotonic()+interval
        path=task.get('source_path','')
        if not path:
            return {'state':'manual','message':'此任务为人工刷新；未指定本地文件'}
        try:
            digest=file_digest(path)
            if self.hashes.get(key)==digest:
                return {'state':'unchanged','message':'文件未变化；不代表平台无上新'}
            items=read_file(path)
            result=import_items(self.store,items)
            self.hashes[key]=digest
            self.errors[key]=0
            task['last_success']=now();task['last_error']=''
            self.store.save_task(task)
            self.store.add_notification('任务完成',task['name']+' · 本地文件更新 '+str(result))
            return {'state':'ok','message':str(result)}
        except (OSError,ValueError,UnicodeError) as e:
            count=self.errors.get(key,0)+1
            self.errors[key]=count
            self.next_run[key]=time.monotonic()+min(3600,interval*2**min(count,5))
            task['last_error']=str(e)
            self.store.save_task(task)
            self.store.add_notification('数据源失效',task['name']+' · '+str(e))
            return {'state':'error','message':str(e)}

    def tick(self):
        return [r for t in self.store.tasks() if (r:=self.run_task(t)) is not None]
