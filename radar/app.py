"""Chinese local desktop UI. Tkinter is included in python.org Windows Python."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
from pathlib import Path
import json
import queue
import sqlite3
import time
import tkinter as tk
from tkinter import ttk,messagebox,filedialog,simpledialog
import webbrowser
from . import __version__
from .db import Store
from .model import Listing,yuan,cents,safe_url,now,norm,observation_time
from .image_quality import image_counts,verified_count,screen_image_urls
from .browser_import import BrowserBatch,merge_browser_items
from .engine import analyse,price_summary,DEFAULT_COSTS,task_match,profit,prepare_asking_index
from .imports import import_file,import_items,parse_text,export_file
from .ledger import totals,trades,save_trade,trade_cost,cash_event
from .monitor import LocalMonitor
from .paths import resource,user_data
from .dialogs import Form,listing_dialog,task_dialog,text_dialog,trade_dialog,preview_import,confirm_browser_observation
from .notify import desktop_notify,desktop_cleanup


class App(tk.Tk):
    def __init__(self,data_dir=None,demo=False):
        super().__init__()
        self.title(f'Secondhand Radar Pro {__version__} · 闲鱼信息差雷达 Pro'+('【模拟数据演示】' if demo else ''))
        width=min(1440,self.winfo_screenwidth())
        height=min(950,self.winfo_screenheight()-70)
        self.geometry(f'{width}x{height}');self.minsize(min(1120,width),min(760,height))
        self.demo=demo;self.data_dir=Path(data_dir or user_data(demo));self.data_dir.mkdir(parents=True,exist_ok=True)
        self.store=Store(self.data_dir/'radar.sqlite3',demo)
        self.pool=ThreadPoolExecutor(max_workers=1);self.jobs=queue.Queue();self.busy=False
        self.worker_store=None;self.worker_monitor=None;self.closed=False;self.paused=False;self.ui_errors=[]
        self.current_rows=[];self.analyses={};self.items={};self.page=0;self.sort_col='score';self.sort_reverse=True
        self.theme=self.store.get_setting('theme','浅色');self.status=tk.StringVar(value='就绪 · 零成本观察模式')
        self.search=tk.StringVar();self.grade_filter=tk.StringVar(value='全部');self.task_filter=tk.StringVar(value='全部任务')
        self.scope_filter=tk.StringVar(value='当前观察')
        self._style();self._build();self.refresh()
        self.protocol('WM_DELETE_WINDOW',self.shutdown)
        self.jobs_after=self.after(150,self.poll_jobs);self.monitor_after=self.after(5000,self.monitor_tick)
        if self.store.recovery_message:self.after(250,lambda:messagebox.showwarning('数据库恢复',self.store.recovery_message,parent=self))

    def _style(self):
        style=ttk.Style(self);style.theme_use('clam')
        dark=self.theme=='深色'
        self.colors={'bg':'#101827' if dark else '#f1f5fa','panel':'#182438' if dark else '#ffffff',
          'fg':'#e6edf7' if dark else '#172840','muted':'#a4b4cc' if dark else '#52657d',
          'accent':'#69b5ff' if dark else '#145cad','line':'#2a3b55' if dark else '#dce5f0'}
        c=self.colors
        self.configure(bg=c['bg'])
        font=('Microsoft YaHei UI' if __import__('os').name=='nt' else 'Noto Sans CJK SC',10)
        style.configure('.',background=c['bg'],foreground=c['fg'],font=font)
        style.configure('TFrame',background=c['bg']);style.configure('Card.TFrame',background=c['panel'])
        style.configure('TLabel',background=c['bg'],foreground=c['fg'])
        style.configure('Muted.TLabel',foreground=c['muted'])
        style.configure('Title.TLabel',font=(font[0],23,'bold'))
        style.configure('Big.TLabel',font=(font[0],22,'bold'),foreground=c['accent'])
        style.configure('TButton',padding=(12,7),background=c['panel'],bordercolor=c['line'])
        style.map('TButton',background=[('active',c['line'])])
        style.configure('Accent.TButton',background='#185faf',foreground='white')
        style.map('Accent.TButton',background=[('active','#2678ce')])
        style.configure('TEntry',fieldbackground=c['panel'],foreground=c['fg'],padding=5)
        style.configure('TCombobox',fieldbackground=c['panel'],foreground=c['fg'],padding=4)
        style.map('TCombobox',fieldbackground=[('readonly',c['panel'])],foreground=[('readonly',c['fg'])])
        style.configure('Treeview',background=c['panel'],fieldbackground=c['panel'],foreground=c['fg'],rowheight=33,borderwidth=0)
        style.configure('Treeview.Heading',background=c['line'],foreground=c['fg'],padding=7,font=(font[0],10,'bold'))
        style.map('Treeview',background=[('selected','#175caa')],foreground=[('selected','white')])
        style.configure('TNotebook',background=c['bg'],borderwidth=0)
        style.configure('TNotebook.Tab',padding=(17,10),background=c['line'])
        style.map('TNotebook.Tab',background=[('selected',c['panel'])])

    def button(self,parent,text,command,accent=False):
        b=ttk.Button(parent,text=text,command=lambda:self.guard(command),style='Accent.TButton' if accent else 'TButton')
        b.pack(side='left',padx=(0,7),pady=4);return b

    @staticmethod
    def fit_import_buttons(bar):
        """Reflow the existing buttons when Windows text scaling would clip an import action."""
        buttons=bar.winfo_children()
        for btn in buttons:btn.pack_forget()
        def reflow(width):
            sizes=[btn.winfo_reqwidth()+7 for btn in buttons]
            for columns in range(len(sizes),0,-1):
                if sum(max(sizes[i::columns]) for i in range(columns))<=width:break
            if getattr(bar,'columns',None)==columns:return
            bar.columns=columns
            for index,btn in enumerate(buttons):
                btn.grid(row=index//columns,column=index%columns,sticky='w',padx=(0,7),pady=4)
        reflow(1440)
        bar.bind('<Configure>',lambda event:reflow(event.width))

    def guard(self,func):
        try:return func()
        except Exception as e:
            self.status.set('操作未完成：'+str(e)[:150]);messagebox.showerror('操作未完成',str(e),parent=self)

    def report_callback_exception(self,exc,val,tb):
        import traceback
        message=''.join(traceback.format_exception(exc,val,tb));self.ui_errors.append(message)
        (self.data_dir/'ui-error.log').write_text(message,encoding='utf-8')
        self.status.set('界面操作异常，详情已保存到本地ui-error.log')

    def _build(self):
        top=ttk.Frame(self,padding=(22,15,22,8));top.pack(fill='x')
        ttk.Label(top,text='闲鱼信息差雷达 Pro',style='Title.TLabel').pack(side='left')
        self.button(top,'浅色 / 深色',self.toggle_theme)
        self.button(top,'暂停全部监控',self.pause)
        self.button(top,'使用手册',self.manual)
        bar=ttk.Frame(self,padding=(23,0,23,12));bar.pack(fill='x')
        text='模拟数据演示 · 独立数据库 · 所有数字均为测试，不能用于交易' if self.demo else '零成本观察 · 无自动交易 · 挂牌价 ≠ 成交价 · 综合评分是筛选指标，不是成功率'
        ttk.Label(bar,text=text,foreground='#a35700' if not self.demo else '#b23b35').pack(anchor='w')
        self.book=ttk.Notebook(self);self.book.pack(fill='both',expand=True,padx=18,pady=3)
        self.pages={}
        for key,label in [('dash','机会榜'),('sources','数据与导入'),('tasks','监控任务'),('market','价格数据库'),
                          ('calc','利润试算'),('ledger','模拟与资金'),('images','本地图片'),('notices','通知中心'),('settings','设置与备份')]:
            page=ttk.Frame(self.book,padding=14);self.book.add(page,text=label);self.pages[key]=page
        self.build_dash();self.build_sources();self.build_tasks();self.build_market();self.build_calc()
        self.build_ledger();self.build_images();self.build_notices();self.build_settings()
        ttk.Label(self,textvariable=self.status,style='Muted.TLabel',padding=(20,9)).pack(fill='x')

    def tree(self,parent,columns,height=10):
        frame=ttk.Frame(parent);frame.pack(fill='both',expand=True)
        tree=ttk.Treeview(frame,columns=[c[0] for c in columns],show='headings',height=height,selectmode='browse')
        for key,label,width in columns:
            tree.heading(key,text=label);tree.column(key,width=width,minwidth=65,stretch=False)
        y=ttk.Scrollbar(frame,orient='vertical',command=tree.yview);x=ttk.Scrollbar(frame,orient='horizontal',command=tree.xview)
        tree.configure(yscrollcommand=y.set,xscrollcommand=x.set)
        y.pack(side='right',fill='y');x.pack(side='bottom',fill='x');tree.pack(fill='both',expand=True)
        return tree

    def textbox(self,parent,height=9):
        f=ttk.Frame(parent);f.pack(fill='both',expand=True,pady=7)
        t=tk.Text(f,height=height,wrap='word',padx=12,pady=10,bg=self.colors['panel'],fg=self.colors['fg'],
                  relief='flat',font=('Microsoft YaHei UI' if __import__('os').name=='nt' else 'Noto Sans CJK SC',10))
        y=ttk.Scrollbar(f,command=t.yview);t.configure(yscrollcommand=y.set);y.pack(side='right',fill='y');t.pack(fill='both',expand=True)
        return t

    def put(self,widget,text):
        widget.configure(state='normal');widget.delete('1.0','end');widget.insert('1.0',text);widget.configure(state='disabled')

    def build_dash(self):
        p=self.pages['dash'];kpis=ttk.Frame(p);kpis.pack(fill='x',pady=(0,12))
        self.kpis=[]
        for i,label in enumerate(['在售 / 待确认观察','A类人工核实','同组成交证据','可支配现金 / 已还款']):
            f=ttk.Frame(kpis,padding=12);f.pack(side='left',fill='x',expand=True)
            ttk.Label(f,text=label,style='Muted.TLabel').pack(anchor='w')
            v=tk.StringVar(value='—');self.kpis.append(v);ttk.Label(f,textvariable=v,style='Big.TLabel').pack(anchor='w')
        toolbar=ttk.Frame(p);toolbar.pack(fill='x')
        ttk.Entry(toolbar,textvariable=self.search,width=19).pack(side='left',padx=(0,7))
        self.search.trace_add('write',lambda *a:self.apply_filter())
        g=ttk.Combobox(toolbar,textvariable=self.grade_filter,values=['全部','A','B','C'],state='readonly',width=7);g.pack(side='left',padx=(0,7));g.bind('<<ComboboxSelected>>',lambda e:self.apply_filter())
        scope=ttk.Combobox(toolbar,textvariable=self.scope_filter,values=['当前观察','已售或下架','全部记录'],state='readonly',width=11)
        scope.pack(side='left',padx=(0,7));scope.bind('<<ComboboxSelected>>',lambda e:self.apply_filter())
        self.task_combo=ttk.Combobox(toolbar,textvariable=self.task_filter,values=['全部任务'],state='readonly',width=18);self.task_combo.pack(side='left',padx=(0,7));self.task_combo.bind('<<ComboboxSelected>>',lambda e:self.apply_filter())
        self.button(toolbar,'重新分析',self.refresh);self.button(toolbar,'录入商品',self.new_listing,True)
        self.button(toolbar,'导入文件',self.import_dialog)
        columns=[('title','商品 / 型号线索',245),('platform','来源',128),('buy','挂牌价',85),('decision','研究状态',175),('market','同组成交参考',145),
          ('low','保守净利润*',115),('base','基准净利润*',115),('roi','保守ROI*',95),('risk','风险',75),
          ('confidence','可信度',75),('grade','分级',65),('score','研究评分',85),('capital','资金占用',100),
          ('published','发布时间',170),('updated','数据观察时间',170),('state','处理状态',95)]
        self.rank=self.tree(p,columns,8)
        for key,_,_ in columns:self.rank.heading(key,command=lambda k=key:self.sort(k))
        self.rank.bind('<<TreeviewSelect>>',lambda e:self.show_detail());self.rank.bind('<Double-1>',lambda e:self.open_selected())
        controls=ttk.Frame(p);controls.pack(fill='x')
        for label,cmd in [('打开原链接',self.open_selected),('编辑/补证据',self.edit_listing),('标记已观察',lambda:self.mark('已观察')),
                          ('排除',lambda:self.mark('已排除')),('重新待核实',lambda:self.mark('待核实')),('撤销核验',self.revoke_selected),('记录模拟交易',self.new_trade)]:self.button(controls,label,cmd)
        self.button(controls,'上一页',lambda:self.change_page(-1));self.button(controls,'下一页',lambda:self.change_page(1))
        self.page_label=ttk.Label(controls,text='');self.page_label.pack(side='left')
        self.detail=self.textbox(p,8)
        self.put(self.detail,'先录入或导入真实观察数据，再补同组已核验成交凭证。\n* 保守/基准净利润已扣单列风险准备金；预计售价不是可实现成交承诺。\n默认本金为0，无候选会被视为可直接购买。')

    def build_sources(self):
        # Keep the list and instructions reachable on a short, scaled laptop screen.
        page=self.pages['sources']
        canvas=self.source_canvas=tk.Canvas(page,highlightthickness=0)
        scroll=ttk.Scrollbar(page,orient='vertical',command=canvas.yview)
        scroll.pack(side='right',fill='y')
        canvas.pack(fill='both',expand=True)
        canvas.configure(yscrollcommand=scroll.set)
        p=ttk.Frame(canvas)
        panel=canvas.create_window((0,0),window=p,anchor='nw')
        def size_panel(event=None):
            if not canvas.winfo_exists():return
            width=canvas.winfo_width()
            height=max(canvas.winfo_height(),p.winfo_reqheight())
            canvas.itemconfigure(panel,width=width,height=height)
            canvas.configure(scrollregion=(0,0,width,height))
        canvas.bind('<Configure>',size_panel)
        p.bind('<Configure>',lambda e:canvas.after_idle(size_panel))
        ttk.Label(p,text='真实数据入口',font=('Noto Sans CJK SC',16,'bold')).pack(anchor='w')
        ttk.Label(p,text='保存公开网页批量导入，或手动读取一次公开订阅。遇登录、验证码或访问限制请停止。',style='Muted.TLabel',wraplength=970).pack(anchor='w',pady=8)
        bar=ttk.Frame(p);bar.pack(fill='x')
        for label,cmd in [('手动录入商品',self.new_listing),('导入CSV / JSON',self.import_dialog),('粘贴JSON / CSV',self.paste_import),
                          ('导出当前商品',self.export_dialog),('获取空白模板',self.save_template),('旧版JSON迁移',self.legacy_import)]:self.button(bar,label,cmd)
        self.fit_import_buttons(bar)
        bar.bind('<Configure>',lambda e:canvas.after_idle(size_panel),add='+')
        browser_bar=ttk.Frame(p);browser_bar.pack(fill='x')
        self.button(browser_bar,'导入浏览器保存的HTML',self.browser_html_dialog,True)
        self.button(browser_bar,'读取刚复制的网页商品',self.browser_clipboard_dialog)
        self.button(browser_bar,'单次读取 V2EX 公开订阅',self.read_public_feed)
        self.button(browser_bar,'浏览器导入操作说明',self.browser_help)
        self.button(browser_bar,'转转授权查询',self.read_authorized_zz)
        self.fit_import_buttons(browser_bar)
        browser_bar.bind('<Configure>',lambda e:canvas.after_idle(size_panel),add='+')
        bar=ttk.Frame(p);bar.pack(fill='x');self.button(bar,'打开选中平台/官方文档',self.open_source)
        self.button(bar,'数据源与授权说明',self.research)
        self.source_tree=self.tree(p,[('name','平台 / 数据源',150),('status','接入状态',200),('mode','当前支持方式',230),('limits','范围及限制',600)],7)
        self.source_rows=json.loads(resource('data/sources.json').read_text(encoding='utf-8'))
        for i,s in enumerate(self.source_rows):self.source_tree.insert('', 'end',iid=str(i),values=[s[k] for k in ('name','status','mode','limits')])
        t=self.textbox(p,10);self.put(t,'导入字段：title, platform, url, asking_price, brand, model, variant, condition, completeness, category, description, region, published_at, collected_at。金额单位为元。\n\n真实成交价另填 sold_price，并必须有 sold_at、订单/收款凭证、transaction_id、verifier、evidence_verified=true；软件仅记录用户的核验声明。不能使用“已售”标签推断成交价。\n\n任务可以定期检查你指定的本地文件是否更新。定时检查文件不表示平台实时监控，文件未变化也不表示没有上新。\n\n当前没有已获授权并验证的无人值守平台采集器。实际使用流程：打开平台 → 人工检查 → 录入/导入 → 查看机会榜与证据 → 只做人工核实。')

    def build_tasks(self):
        p=self.pages['tasks'];bar=ttk.Frame(p);bar.pack(fill='x')
        for label,cmd in [('创建任务',self.new_task),('编辑',self.edit_task),('复制',self.copy_task),('启用/暂停',self.toggle_task),
                          ('删除',self.delete_task),('载入默认模板',self.load_tasks),('立即检查本地文件',self.check_tasks),('选择任务文件',self.choose_task_file)]:self.button(bar,label,cmd)
        self.task_tree=self.tree(p,[('name','名称',230),('enabled','状态',90),('keywords','关键词',220),('frequency','本地检查间隔',130),
          ('path','CSV/JSON来源路径',320),('last','上次成功观察',180),('error','错误/未配置说明',300)],14)
        ttk.Label(p,text='60 / 300 / 900秒是本地文件检查档位，不是平台允许采集频率。默认模板暂停；可自由新增类别、品牌和型号。',style='Muted.TLabel').pack(anchor='w',pady=10)

    def build_market(self):
        p=self.pages['market'];bar=ttk.Frame(p);bar.pack(fill='x')
        self.button(bar,'补录商品/成交凭证',self.new_listing)
        self.button(bar,'刷新价格统计',self.refresh)
        ttk.Label(bar,text='只按完全相同品牌、型号、版本、成色及配件分组',style='Muted.TLabel').pack(side='left',padx=8)
        self.market_tree=self.tree(p,[('group','同组商品',460),('n','90日成交数',110),('ask','挂牌样本数',110),('range','有效参考区间',170),
            ('median','中位数',110),('change30','30日变化',100),('change90','90日变化',100),('fresh','最新成交距今',130),('ready','证据状态',220)],9)
        self.market_tree.bind('<<TreeviewSelect>>',lambda e:self.market_detail())
        self.market_text=self.textbox(p,12)

    def build_calc(self):
        p=self.pages['calc'];fields=[('buy','买入价（元）','text'),('ideal','理想卖价（元）','text'),('base','基准卖价（元）','text'),
          ('conservative','保守卖价（元）','text')]
        self.calc_vars={};form=ttk.Frame(p);form.pack(fill='x')
        for i,(key,label,_) in enumerate(fields):
            ttk.Label(form,text=label).grid(row=0,column=i,sticky='w',padx=8)
            v=tk.StringVar(value='');self.calc_vars[key]=v;ttk.Entry(form,textvariable=v,width=20).grid(row=1,column=i,padx=8,pady=8)
        bar=ttk.Frame(p);bar.pack(fill='x');self.button(bar,'计算三种情景',self.calculate,True);self.button(bar,'编辑费用与门槛',self.edit_costs)
        ttk.Label(p,text='手动试算使用你填写的假设售价，不能作为成交证据或实际收入。',style='Muted.TLabel').pack(anchor='w',pady=10)
        self.calc_text=self.textbox(p,22)

    def build_ledger(self):
        p=self.pages['ledger'];self.money_summary=tk.StringVar()
        ttk.Label(p,textvariable=self.money_summary,font=('Noto Sans CJK SC',12),wraplength=1250).pack(anchor='w',pady=(0,10))
        bar=ttk.Frame(p);bar.pack(fill='x')
        for label,cmd in [('新增模拟/实际记录',lambda:self.new_trade(False)),('编辑选中记录',self.edit_trade),('记录实际还款',lambda:self.record_cash('还款')),
                          ('资金流入',lambda:self.record_cash('资金流入')),('资金取出',lambda:self.record_cash('资金取出')),('设置本金与还款目标',self.set_capital),('资金明细',self.cash_history)]:self.button(bar,label,cmd)
        self.trade_tree=self.tree(p,[('title','商品',260),('mode','模拟 / 实际',100),('at','假设买入 / 记录时间',200),('buy','总成本',110),('sale','记录卖价',110),
           ('received','真正到账货款',130),('profit','模拟 / 已实现净利润',160),('closed','结算状态',110),('exit','退出证据',170)],13)
        ttk.Label(p,text='只记录已发生的事实，不执行购买/支付。未售出的预计利润、模拟利润都不会增加现金或已还款金额。',style='Muted.TLabel').pack(anchor='w',pady=10)

    def build_images(self):
        p=self.pages['images'];ttk.Label(p,text='本地图片辅助 · 默认不联网',font=('Noto Sans CJK SC',16,'bold')).pack(anchor='w')
        ttk.Label(p,text='支持文件指纹、可选dHash相似图和本地Tesseract OCR。尚未实现外观型号、真伪、损坏及缺件视觉模型。',style='Muted.TLabel').pack(anchor='w',pady=10)
        bar=ttk.Frame(p);bar.pack(fill='x');self.ocr=tk.BooleanVar(value=False);ttk.Checkbutton(bar,text='使用已安装的本地Tesseract OCR',variable=self.ocr).pack(side='left',padx=8)
        self.button(bar,'选择本地图片分析',self.check_image,True)
        self.image_text=self.textbox(p,25)

    def build_notices(self):
        p=self.pages['notices'];bar=ttk.Frame(p);bar.pack(fill='x');self.button(bar,'全部标为已读',self.read_notices);self.button(bar,'测试桌面提醒',self.test_notification)
        self.notice_tree=self.tree(p,[('at','时间',230),('kind','类型',150),('read','状态',75),('text','内容',850)],18)

    def build_settings(self):
        p=self.pages['settings'];bar=ttk.Frame(p);bar.pack(fill='x')
        for label,cmd in [('费用、风险与筛选门槛',self.edit_costs),('完整数据库备份',self.backup),('恢复备份',self.restore),('删除当前数据',self.clear_data),('打开数据文件夹',self.open_data_dir)]:self.button(bar,label,cmd)
        self.settings_text=self.textbox(p,22)

    def costs(self):
        config=dict(DEFAULT_COSTS,**self.store.get_setting('costs',{}))
        config['budget']=max(0,totals(self.store)['cash'])
        return config

    def refresh(self):
        self.items={i.key:i for i in self.store.listings()};c=self.costs();summaries={}
        self.asking_index=prepare_asking_index(self.items.values())
        self.analyses={}
        for key,item in self.items.items():
            if item.group not in summaries:summaries[item.group]=price_summary(self.store.samples(item.group))
            self.analyses[key]=analyse(item,self.store,c,summary=summaries[item.group],asking_rows=self.asking_index)
        self.apply_filter();t=totals(self.store)
        self.kpis[0].set(str(sum(i.state in ('在售','未知') for i in self.items.values())))
        self.kpis[1].set(str(sum(a['grade']=='A' for a in self.analyses.values())))
        self.kpis[2].set(str(self.store.active_sample_count()))
        self.kpis[3].set('¥'+yuan(t['cash'])+' / ¥'+yuan(t['repaid']))
        self.task_map={x['name']+' ['+x['id'][:5]+']':x for x in self.store.tasks()}
        self.task_combo.configure(values=['全部任务']+list(self.task_map))
        if self.task_filter.get() not in self.task_map:self.task_filter.set('全部任务')
        self.task_tree.delete(*self.task_tree.get_children())
        for x in self.store.tasks():self.task_tree.insert('','end',iid=x['id'],values=[x['name'],'启用' if x.get('enabled') else '暂停',x.get('keywords',''),str(x.get('frequency',300))+'秒',x.get('source_path',''),x.get('last_success','—'),x.get('last_error','') or ('仅人工刷新' if not x.get('source_path') else '')])
        self.market_groups={};self.market_tree.delete(*self.market_tree.get_children())
        for i,group in enumerate(sorted({x.group for x in self.items.values() if x.group})):
            same=[x for x in self.items.values() if x.group==group];s=summaries[group];ident=str(i);self.market_groups[ident]=(group,s,same)
            label=' / '.join([same[0].brand,same[0].model,same[0].variant,same[0].condition,same[0].completeness])
            self.market_tree.insert('','end',iid=ident,values=[label,s['n'],sum(x.state=='在售' for x in same),
               '¥'+yuan(s['q1'])+'–'+yuan(s['q3']) if s['sufficient'] else '不足，不估公允价',yuan(s.get('median')) if s['sufficient'] else '—',
               str(s.get('change30'))+'%' if s.get('change30') is not None else '—',str(s.get('change90'))+'%' if s.get('change90') is not None else '—',str(s.get('newest_age_days','—')),s['reason']])
        self.refresh_ledger();self.refresh_notices()
        self.put(self.settings_text,'模式：'+('模拟数据演示' if self.demo else '零成本观察')+'\n本地数据位置：'+str(self.data_dir)+'\n\n全部费用单位为元；rate为百分比。平台费尚未核验时只能作为假设。\n'+self.cost_text(c)+'\n\n版本 '+__version__+' · SQLite schema 3\n仅在你主动确认后单次读取公开订阅或执行转转授权查询。没有自动购买或自启动服务。\n完整备份包含任务、价格历史、成交核验声明、撤销审计、资金记录及设置；不复制外部图片/凭证文件。请自行一并保存凭证。')
        self.status.set(f"已分析 {len(self.items)} 条 · {'模拟' if self.demo else '真实观察'}库 · 最后分析 {datetime.now().strftime('%H:%M:%S')} · 平台数据时间以每条观察时间为准")

    def apply_filter(self):
        if not hasattr(self,'rank'):return
        search=norm(self.search.get());grade=self.grade_filter.get();task=getattr(self,'task_map',{}).get(self.task_filter.get())
        rows=[]
        for key,item in self.items.items():
            a=self.analyses[key]
            past=item.state in ('已售','下架')
            if (self.scope_filter.get()=='当前观察' and past) or (self.scope_filter.get()=='已售或下架' and not past):continue
            if search and search not in norm(item.title+' '+item.model+' '+item.platform):continue
            if task and not task_match(item,task):continue
            if task:a=analyse(item,self.store,self.costs(),task,summary=a['summary'],asking_rows=self.asking_index)
            if grade!='全部' and a['grade']!=grade:continue
            rows.append((key,item,a))
        def sort_value(row):
            _,item,a=row;p=a['profit'];col=self.sort_col
            return {'title':item.title,'platform':item.platform,'buy':item.asking_price,'market':a['summary'].get('median',-10**12),
              'low':p['conservative']['after_reserve'] if p else -10**12,'base':p['base']['after_reserve'] if p else -10**12,
              'roi':p['conservative']['roi'] if p else -10**12,'risk':{'高':3,'中':2,'待核验':1,'未定':0}.get(a['risk'],0),
              'confidence':a['confidence'],'grade':a['grade'],'decision':a['decision_status'],'score':a['score'],'capital':p['capital'] if p else item.asking_price,
              'published':item.published_at,'updated':observation_time(item),'state':item.review_state}.get(col,a['score'])
        rows.sort(key=sort_value,reverse=self.sort_reverse);self.current_rows=rows;self.render_rank()

    def render_rank(self):
        if self.rank.selection():self.put(self.detail,'选择商品查看最新证据及状态。')
        self.rank.delete(*self.rank.get_children());self.page=max(0,min(self.page,max(0,(len(self.current_rows)-1)//250)))
        for key,item,a in self.current_rows[self.page*250:(self.page+1)*250]:
            p=a['profit'];s=a['summary']
            self.rank.insert('','end',iid=key,values=[item.title+' · '+item.model,item.platform,yuan(item.asking_price),a['decision_status'],
              '¥'+yuan(s['q1'])+'–'+yuan(s['q3']) if s['sufficient'] else f"证据不足 ({s['n']}条)",
              yuan(p['conservative']['after_reserve']) if p else '—',yuan(p['base']['after_reserve']) if p else '—',
              str(p['conservative']['roi'])+'%' if p else '—',a['risk'],str(a['confidence'])+'/100',a['grade'],a['score'],
              yuan(p['capital']) if p else '—',item.published_at or '未提供',observation_time(item) or '未确认',item.review_state])
        self.page_label.configure(text=f'{self.page+1}页 / {len(self.current_rows)}条 · 每页250')

    def change_page(self,n):self.page+=n;self.render_rank()
    def sort(self,col):self.sort_reverse=not self.sort_reverse if self.sort_col==col else True;self.sort_col=col;self.apply_filter()
    def selected(self):
        sel=self.rank.selection();return self.items.get(sel[0]) if sel else None

    def show_detail(self):
        item=self.selected()
        if not item:return
        task=getattr(self,'task_map',{}).get(self.task_filter.get())
        a=analyse(item,self.store,self.costs(),task,summary=self.analyses[item.key]['summary'],asking_rows=self.asking_index);p=a['profit']
        image_info=screen_image_urls(item.raw_image_urls or item.image_urls)
        candidate_images=screen_image_urls(item.image_urls)['candidate_count']
        text=f"{a['grade']}类 · {a['label']} · 研究评分 {a['score']}/100（不是成功率）\n{item.title}\n{item.url}\n价格性质：{item.price_kind}；记录状态：{item.state}（网页状态仅反映观察当时）\n来源页：{item.source_page or item.url}\n图片：原始URL {image_info['raw_count']}，非占位候选 {candidate_images}；候选URL未下载/解码验证\n网页观察时间：{item.page_observed_at or '未确认'}（依据：{item.observation_time_basis}）\n文件保存时间：{item.file_saved_at or '未知/未提供'}（文件mtime，不能代替观察时间）\n导入时间：{item.imported_at or '旧记录未知'}\n商品发布时间：{item.published_at or '未公开，绝不使用保存时间或卖家活跃时间替代'}\n运费线索：{item.shipping_text or '未填写，按费用设置假设'}\n"
        text+=f'导入时本地解码有效 {verified_count(item)} 张（不证明实拍或真伪）\n'
        text+=f'报价原文：{item.asking_evidence or "未提供"}\n来源摘要：{item.capture_hash or "未提供"}\n'
        text+=f'型号与版本：{item.brand or "未知"} / {item.model or "未知"} / {item.variant or "未知"}\n'
        if item.notes:text+='备注：'+item.notes+'\n'
        if item.observation_notes:text+='本次观察：'+item.observation_notes+'\n'
        if item.project_price is not None:
            text+=f'平台公示项目成交价 {yuan(item.project_price)} {item.project_unit}。未披露成交时刻，不作单件估值。\n'
        if item.sold_price is not None:
            text+=f'本条人工核验成交价 ¥{yuan(item.sold_price)} · {item.evidence} · 核验人 {item.verifier}\n'
        text+='\n定价状态：'+a['pricing_status']+'\n待办：'+'；'.join(a['pending_checks'])+'\n'
        text+='\n研究依据：\n'+'\n'.join('• '+r for r in a['reasons'])
        text+='\n\n评分组成：'+'；'.join(f'{k} {v}' for k,v in a['components'].items())
        if p:text+='\n\n'+self.profit_text(p)
        text+='\n\n挂牌变动历史：\n'+'\n'.join(f"{r['observed_at'] if r['observed_at'] and r['kind']!='观察时间未知' else '未确认观察时间'} · {r['kind']} · ¥{yuan(r['amount'])}" for r in self.store.history(item.key)[-20:])
        text+='\n\n同组成交证据（用户人工核验声明，软件未认证）：\n'+'\n'.join(f"¥{yuan(s['amount'])} · {s['sold_at']} · {s['evidence']} · 核验人 {s['verifier']}" for s in a['summary'].get('evidence',[])[:20])
        comparable=[] if self.store.identity_conflict(item) else [
            x for x in self.items.values() if x.group and x.group==item.group and x.state=='在售'
            and not self.store.identity_conflict(x)]
        if comparable:
            text+='\n\n同组跨来源挂牌比较（不是成交或套利证据）：\n'+'\n'.join(f'{x.platform} · ¥{yuan(x.asking_price)} · {x.url}' for x in sorted(comparable,key=lambda x:x.asking_price)[:20])
        self.put(self.detail,text)

        history=self.store.evidence_history(item.key)
        if history:
            self.put(self.detail,text+'\n\n核验审计（撤销前证据仍保留）：\n'+
                '\n'.join(f"{e['at']} · {e['action']} · {e['actor']} · {e['reason']}\n撤销/变更前：{e['before_payload']}" for e in history[-12:]))

    def open_selected(self):
        i=self.selected()
        if not i:raise ValueError('请先选择商品')
        if not i.url:raise ValueError('该记录没有商品链接')
        if not webbrowser.open(safe_url(i.url)):
            raise ValueError('系统浏览器未能打开商品，请从详情复制原链接后重试')

    def mark(self,state):
        i=self.selected()
        if i:self.store.review(i.key,state);self.refresh()

    def new_listing(self):
        item=listing_dialog(self,demo=self.demo)
        if item:import_items(self.store,[item],mode='manual',actor=item.verifier or '本机用户',reason='用户主动录入');self.refresh()

    def edit_listing(self):
        old=self.selected()
        if not old:raise ValueError('请先选择商品')
        item=listing_dialog(self,old,self.demo)
        if item:
            if item.key!=old.key:raise ValueError('编辑时不可改变商品链接/平台/ID；请另建记录，避免混合商品历史')
            if (old.sold_price is not None and (item.sold_price is None or not item.evidence_verified)) or (old.item_checked and not item.item_checked):
                raise ValueError('撤销请使用独立的“撤销核验”按钮；此次编辑未保存')
            entry=Form(self,'记录人工编辑原因',[('actor','操作者','text'),('reason','编辑/更正原因（不会删除旧证据）','text')],
                       {'actor':item.verifier or '本机用户'},size='650x270').show()
            if entry:import_items(self.store,[item],mode='manual',actor=entry['actor'],reason=entry['reason']);self.refresh()

    def revoke_selected(self):
        item=self.selected()
        if not item:raise ValueError('请先选择商品')
        entry=Form(self,'单独撤销核验（原证据保留在审计历史）',
            [('actor','操作者','text'),('reason','撤销原因（必填）','text'),('sale','撤销当前成交核验','bool'),('item_check','撤销实物核验','bool')],
            {'actor':item.verifier or '本机用户','sale':bool(item.sold_price or item.evidence or item.evidence_verified),
             'item_check':bool(item.item_checked and not item.evidence)},size='750x350').show()
        if not entry:return
        if not messagebox.askyesno('确认显式撤销','此次撤销会退出相应有效统计，撤销前凭证及原因会保留。确认？',parent=self):return
        self.store.revoke_verification(item.key,actor=entry['actor'],reason=entry['reason'],confirmed=True,sale=entry['sale'],item_check=entry['item_check']);self.refresh()

    def run_job(self,func,callback=None):
        if self.busy:raise ValueError('正在处理上一任务，请稍候')
        self.busy=True;self.status.set('正在处理，界面仍可查看历史数据…')
        def job():
            try:
                if self.worker_store is None:self.worker_store=Store(self.store.path,self.demo)
                value=func(self.worker_store);self.jobs.put((True,value,callback))
            except Exception as e:self.jobs.put((False,str(e),callback))
        self.pool.submit(job)

    def poll_jobs(self):
        if self.closed:return
        try:
            ok,result,callback=self.jobs.get_nowait();self.busy=False
            if ok:
                self.refresh()
                if callback:callback(result)
                if not isinstance(result,BrowserBatch):
                    if self.store.get_setting('desktop_notifications',False):desktop_notify('二手雷达 · 更新',str(result)[:230],self.winfo_id())
            else:messagebox.showerror('操作失败',result,parent=self);self.status.set(result[:200])
        except queue.Empty:pass
        self.jobs_after=self.after(150,self.poll_jobs)

    def import_dialog(self):
        path=filedialog.askopenfilename(filetypes=[('CSV / JSON','*.csv *.json')],parent=self)
        if path:self.run_job(lambda store:import_file(store,path),lambda result:messagebox.showinfo('导入完成',str(result),parent=self))

    def paste_import(self):
        text=text_dialog(self,'粘贴用户主动提供的JSON / CSV')
        if text:
            kind='json' if text.lstrip().startswith(('[','{')) else 'csv'
            items=parse_text(text,kind);self.run_job(lambda store:import_items(store,items))

    def browser_help(self):
        text_dialog(self,'浏览器辅助导入：不逐件填写',resource('docs/浏览器辅助导入.md').read_text(encoding='utf-8'),False)

    def read_public_feed(self):
        if self.demo:
            raise ValueError('请在真实观察库中读取公开订阅')
        from .public_feed import FEED_URL,fetch_once
        if not messagebox.askyesno('一次公开读取',
                '仅发送一次 GET 请求到\n'+FEED_URL+
                '\n不发送本地商品或凭据，不自动跟踪。仅提取明确实物报价，预览确认后写入。',parent=self):
            return
        self.run_job(lambda store:fetch_once(),self.browser_preview)

    def read_authorized_zz(self):
        if self.demo or self.busy:
            raise ValueError('请在空闲的真实观察库中发起查询')
        from .zhuanzhuan import ENDPOINT,search_once
        keyword=simpledialog.askstring('转转授权查询','使用转转官方授权，单次查询，不自动翻页。尚未取得真实授权响应验证。\n查询关键词（最多80字）',parent=self)
        if not keyword or not keyword.strip():return
        if not messagebox.askyesno('确认官方授权范围',
                '仅限你已有转转官方搜索授权。程序向以下固定地址发送协议握手和一次关键词搜索。\n'
                +ENDPOINT+'\n不读取浏览器会话，不保存授权值。预览确认前不会入库。没有授权请取消。',parent=self):
            return
        token=simpledialog.askstring('仅本次使用','只在本机输入平台为此用途颁发的 Bearer 值（不含前缀）。\n不要输入账号密码或浏览器 Cookie。',parent=self,show='*')
        if not token:return
        self.run_job(lambda store:search_once(keyword,token),self.browser_preview)

    def browser_preview(self,batch):
        if self.demo:
            raise ValueError('真实网页请用普通启动的真实观察库导入，演示库拒绝混入真实商品')
        counts=image_counts(batch.items)
        summary=(f'解析到 {len(batch.items)} 条网页展示，尚未写入。请核对来源和价格。\n'
                 f'有原始 URL 的商品 {counts["raw_url_records"]} 条，含被过滤 URL 的商品 {counts["filtered_url_records"]} 条，'
                 f'非占位候选图商品 {counts["candidate_url_records"]} 条。\n'
                 f'本地解码有效的商品 {counts["decoded_image_records"]} 条，共 {counts["unique_decoded_images"]} 张不同图片。'
                 '候选 URL 未下载/解码验证。\n\n')
        rows='\n\n'.join(
            f'{i+1}. {x.platform} · ¥{yuan(x.asking_price)} · {x.title}\n'
            f'   {x.price_kind} / {x.state} · {x.url}\n'
            f'   观察 {x.page_observed_at or "未确认"}（{x.observation_time_basis}） · 文件 mtime {x.file_saved_at or "无"}'
            f' · 发布 {x.published_at or "未公开"}\n'
            f'   价格原文 {x.asking_evidence or "未提供"} · {x.notes}'
            + (f'\n   公示项目成交价 {yuan(x.project_price)} {x.project_unit}，不参与单件估值' if x.project_price is not None else '')
            for i,x in enumerate(batch.items))
        warnings='\n'.join(dict.fromkeys(batch.warnings))
        if not preview_import(self,summary+warnings+'\n\n'+rows+'\n\n确认后整批写入观察库，不产生任何交易。'):
            return
        def done(result):
            messagebox.showinfo('网页批量导入完成',
                f'新增 {result["new"]}，变价 {result["changed"]}，未变价或保留较强记录 {result["unchanged"]}。\n'
                '未把网页报价当作成交价。已售记录可在机会榜切换到“已售或下架”复核。', parent=self)
        self.run_job(lambda store:import_items(store,batch.items),done)


    def browser_html_dialog(self):
        from .browser_import import open_saved_page
        paths=filedialog.askopenfilenames(filetypes=[('浏览器保存的网页','*.html *.htm')],parent=self)
        if not paths:return
        batches=[]
        for path in paths:
            initial=open_saved_page(path)
            confirmation=confirm_browser_observation(self,Path(path).name,initial.saved_at,initial.suggested_at)
            if confirmation is None:return
            batches.append(initial.parse(observed_at=confirmation['observed_at'] if confirmation['confirmed'] else '',observation_confirmed=confirmation['confirmed']))
        items=merge_browser_items([x for batch in batches for x in batch.items])
        self.browser_preview(BrowserBatch(items,sorted({w for b in batches for w in b.warnings}),batches[0].source_url,batches[0].observed_at,batches[0].sha256))

    def browser_clipboard_dialog(self):
        from .clipboard_html import read_windows_html
        from .browser_import import parse_browser_html
        html=read_windows_html()
        confirmation=confirm_browser_observation(self,'刚主动复制的网页（无文件保存时间）')
        if confirmation is None:return
        batch=parse_browser_html(html,fresh_clipboard=True,observed_at=confirmation['observed_at'] if confirmation['confirmed'] else '',observation_confirmed=confirmation['confirmed'])
        self.browser_preview(batch)

    def legacy_import(self):
        from .legacy import convert_legacy
        text=text_dialog(self,'粘贴旧版HTML导出的JSON · 所有旧成交声明降级为待核验')
        if text:
            items,warnings=convert_legacy(text,self.demo);import_items(self.store,items);self.refresh()
            messagebox.showinfo('迁移结果',f'已迁移 {len(items)} 条。\n'+'\n'.join(warnings),parent=self)

    def export_dialog(self):
        path=filedialog.asksaveasfilename(defaultextension='.json',filetypes=[('JSON（精确保留文本）','*.json'),('CSV（公式防护）','*.csv')],parent=self)
        if path:export_file(self.store,path);self.status.set('已导出商品。资金、任务与完整历史请用数据库备份。')

    def save_template(self):
        path=filedialog.asksaveasfilename(initialfile='商品导入空白模板.csv',defaultextension='.csv',parent=self)
        if path:Path(path).write_bytes(resource('examples/import_template.csv').read_bytes());self.status.set('已保存空白模板')

    def open_source(self):
        sel=self.source_tree.selection()
        if sel:webbrowser.open(safe_url(self.source_rows[int(sel[0])]['url']))

    def research(self):text_dialog(self,'数据源调查与授权边界',resource('docs/数据源调查.md').read_text(encoding='utf-8'),False)
    def manual(self):text_dialog(self,'使用手册',resource('docs/使用手册.md').read_text(encoding='utf-8'),False)

    def get_task(self):
        sel=self.task_tree.selection()
        return next((x for x in self.store.tasks() if sel and x['id']==sel[0]),None)
    def new_task(self):
        t=task_dialog(self)
        if t:self.store.save_task(t);self.refresh()
    def edit_task(self):
        t=self.get_task()
        if t:
            result=task_dialog(self,t)
            if result:self.store.save_task(result);self.refresh()
    def copy_task(self):
        t=self.get_task()
        if t:t.pop('id');t['name']+=' 副本';t['enabled']=False;self.store.save_task(t);self.refresh()
    def toggle_task(self):
        t=self.get_task()
        if t:t['enabled']=not t.get('enabled',True);self.store.save_task(t);self.refresh()
    def delete_task(self):
        t=self.get_task()
        if t and messagebox.askyesno('删除任务','删除 '+t['name']+'？商品记录会保留。',parent=self):self.store.delete_task(t['id']);self.refresh()
    def choose_task_file(self):
        t=self.get_task()
        if not t:raise ValueError('请先选择任务')
        path=filedialog.askopenfilename(filetypes=[('CSV/JSON','*.csv *.json')],parent=self)
        if path:t['source_path']=path;self.store.save_task(t);self.refresh()
    def load_tasks(self):
        existing={x['name'] for x in self.store.tasks()}
        for t in json.loads(resource('data/task_templates.json').read_text(encoding='utf-8')):
            if t['name'] not in existing:self.store.save_task(t)
        self.refresh()
    def check_tasks(self):
        if self.paused:raise ValueError('全部监控已暂停；再点顶部按钮恢复')
        def run(store):
            if self.worker_monitor is None:self.worker_monitor=LocalMonitor(store)
            return [self.worker_monitor.run_task(t,True) for t in store.tasks() if t.get('enabled')]
        self.run_job(run)
    def monitor_tick(self):
        if self.closed:return
        if not self.paused and not self.busy and any(t.get('enabled') and t.get('source_path') for t in self.store.tasks()):
            def run(store):
                if self.worker_monitor is None:self.worker_monitor=LocalMonitor(store)
                return self.worker_monitor.tick()
            self.run_job(run)
        self.monitor_after=self.after(5000,self.monitor_tick)
    def pause(self):self.paused=not self.paused;self.status.set('全部本地监控已暂停' if self.paused else '本地监控已恢复')

    def market_detail(self):
        sel=self.market_tree.selection()
        if not sel:return
        group,s,same=self.market_groups[sel[0]]
        text=s['reason']+'\n\n'+f"样本：{s['n']}；保留：{s.get('retained',0)}；IQR异常值剔除：{s.get('removed',0)}\n"
        text+='挂牌价只作列表，不作为成交样本；不同平台同一个交易标识仍可能重复，需要人工核验。\n\n15日分段历史（每段≥3条才显示中位数）：\n'
        text+='\n'.join(f"{x['days_ago']}–{x['days_ago']+15}日前：n={x['n']}，中位数 ¥{yuan(x['median'])}" for x in s.get('trend',[]))
        text+='\n\n逐条成交证据：\n'+'\n'.join(f"¥{yuan(x['amount'])} · {x['sold_at']}\n{x['evidence']} · 核验人 {x['verifier']}" for x in s.get('evidence',[]))
        text+='\n\n同组挂牌/已售记录：\n'+'\n'.join(f'{x.state} · ¥{yuan(x.asking_price)} · {x.url}' for x in same[:100])
        self.put(self.market_text,text)

    def profit_text(self,p):
        labels={'ideal':'理想','base':'基准','conservative':'保守'};lines=[]
        for k,label in labels.items():
            if k not in p:continue
            x=p[k];lines.append(f"{label}：卖价 ¥{yuan(x['sale'])}；平台费 ¥{yuan(x['fee'])}；净利润 ¥{yuan(x['net'])}；另扣准备金后 ¥{yuan(x['after_reserve'])}；ROI {x['roi']}%")
        lines.extend([f"实际成本假设合计（不含平台费/准备金）¥{yuan(p['actual_costs'])}；资金占用 ¥{yuan(p['capital'])}",
          f"独立风险准备金 ¥{yuan(p['reserve'])}；盈亏平衡售价 ¥{yuan(p['breakeven'])}；含准备金售价 ¥{yuan(p['breakeven_with_reserve'])}",
          f"无法转卖的潜在损失 ¥{yuan(p['worst_loss'])}（由残值与处置成本假设决定）；持有时间 {p['holding_days'] if p['holding_days'] is not None else '证据不足，未知'} 天"])
        return '\n'.join(lines)
    def cost_text(self,c):
        labels={'buy_shipping':'买入运费','sell_shipping':'卖出运费','packaging':'包装','testing':'检测','repair':'维修','other':'其他',
          'fee_fixed':'平台固定费','fee_min':'最低平台费','fee_cap':'平台费上限（0不限）','reserve':'风险准备金','min_profit':'保守利润门槛','max_loss':'最大损失上限','salvage':'无法转卖时残值','liquidation_cost':'处置成本'}
        return '\n'.join(f'{v}：¥{yuan(c[k])}' for k,v in labels.items())+f"\n平台费率：{c['fee_rate']}%\n费率已核验：{c['fee_verified']}；核验日期：{c['fee_checked_at'] or '无'}\n费率依据：{c['fee_source']}\nROI门槛：{c['min_roi']}%"
    def calculate(self):
        values={k:cents(v.get()) for k,v in self.calc_vars.items()}
        if not values['conservative']<=values['base']<=values['ideal']:raise ValueError('需满足 保守卖价 ≤ 基准卖价 ≤ 理想卖价')
        p=profit(values.pop('buy'),values,self.costs());self.put(self.calc_text,self.profit_text(p)+'\n\n费用假设：\n'+self.cost_text(self.costs()))
    def edit_costs(self):
        c=self.costs();fields=[];money={'buy_shipping':'买入运费','sell_shipping':'卖出运费','packaging':'包装成本','testing':'检测成本','repair':'维修成本','other':'其他成本','fee_fixed':'平台固定费','fee_min':'平台最低费','fee_cap':'平台费封顶（0不限）','reserve':'风险准备金','min_profit':'保守利润门槛','max_loss':'最大可承受损失','salvage':'无法转卖时的残值假设','liquidation_cost':'无法转卖处置成本'}
        data={}
        for k,label in money.items():fields.append((k,label+'（元）','money'));data[k]=yuan(c[k])
        for key,label,kind in [('fee_rate','卖出平台费率（百分比）','text'),('fee_verified','已人工核验当前平台费率','bool'),
          ('fee_source','费率来源URL/规则（明确卖出平台）','text'),('fee_checked_at','核验日期（YYYY-MM-DD）','text'),('min_roi','保守ROI最低要求（%）','text')]:fields.append((key,label,kind));data[key]=c[key]
        raw=Form(self,'费用配置 · 适用于当前全部候选的转售平台假设',fields,data).show()
        if raw:
            for k in money:raw[k]=cents(raw[k])
            raw['min_roi']=float(raw['min_roi'])
            if not 0<=raw['min_roi']<=10000:raise ValueError('ROI门槛无效')
            if raw['fee_verified']:
                from .model import date
                if not raw['fee_source'] or not raw['fee_checked_at']:raise ValueError('核验需同时填写来源和日期')
                d=date(raw['fee_checked_at'])
                if d>datetime.now(timezone.utc):raise ValueError('核验日期不能在未来')
            from .engine import platform_fee
            platform_fee(10000,dict(c,**raw));self.store.set_setting('costs',raw);self.refresh()

    def refresh_ledger(self):
        t=totals(self.store)
        self.money_summary.set(f"可支配现金 ¥{yuan(t['cash'])}    占用本金 ¥{yuan(t['occupied'])}    累计已实现净利润 ¥{yuan(t['profit'])}    实际亏损 ¥{yuan(t['loss'])}\n实际到账货款 ¥{yuan(t['received'])}    未售预计利润 ¥{yuan(t['pending_estimate'])}    模拟利润 ¥{yuan(t['simulation'])}    待售 {t['inventory']}件\n已实际还款 ¥{yuan(t['repaid'])} / ¥{yuan(t['goal'])}    平台费用 ¥{yuan(t['fees'])}    售后损失 ¥{yuan(t['refund_loss'])}")
        self.trade_rows={d['id']:d for d in trades(self.store)};self.trade_tree.delete(*self.trade_tree.get_children())
        for key,d in self.trade_rows.items():
            net=(d['cash_received'] if d['mode']=='实际' else d['sale_price'])-trade_cost(d)
            self.trade_tree.insert('','end',iid=key,values=[d['title'],d['mode'],d['at'],yuan(trade_cost(d)),yuan(d['sale_price']),
              yuan(d['cash_received']) if d['mode']=='实际' else '不计现金',yuan(net) if d.get('closed') else '未实现','完成' if d.get('closed') else '未结算',
              '已记录证据' if d.get('exit_verified') else '未验证'])
    def new_trade(self,use_selected=True):
        item=self.selected() if use_selected else None
        d=trade_dialog(self,item)
        if d:self.record_trade(d)
    def record_trade(self,d):
        if d['mode']=='实际' and not messagebox.askyesno('确认实际记账','仅记录已发生、已有凭证的交易。此操作会修改现金账，软件不会买卖或付款。确认这些金额真实？',parent=self):return
        save_trade(self.store,d);self.refresh()
    def edit_trade(self):
        sel=self.trade_tree.selection()
        if sel:
            d=trade_dialog(self,trade=self.trade_rows[sel[0]])
            if d:self.record_trade(d)
    def record_cash(self,kind):
        raw=Form(self,'记录'+kind,[('amount','实际金额（元）','money'),('note','凭证/日期/说明','text')],size='650x260').show()
        if raw:
            if messagebox.askyesno('确认真实现金记录',f'记录已实际发生的{kind} ¥{raw["amount"]}？',parent=self):cash_event(self.store,kind,cents(raw['amount']),raw['note']);self.refresh()
    def set_capital(self):
        raw=Form(self,'记账初始资金',[('initial','初始本金（元，不含后续追加）','money'),('goal','还款目标（元）','money')],
            {'initial':yuan(self.store.get_setting('initial_capital',0)),'goal':yuan(self.store.get_setting('repayment_goal',150000))},size='650x260').show()
        if raw:self.store.set_setting('initial_capital',cents(raw['initial']));self.store.set_setting('repayment_goal',cents(raw['goal']));self.refresh()
    def cash_history(self):text_dialog(self,'真实现金流水',json.dumps(totals(self.store)['events'],ensure_ascii=False,indent=2),False)

    def check_image(self):
        path=filedialog.askopenfilename(filetypes=[('图片','*.png *.jpg *.jpeg *.webp *.bmp')],parent=self)
        if not path:return
        from .images import inspect_image,duplicates
        item=self.selected();title=item.title if item else '';ocr=self.ocr.get()
        def run(store):
            import uuid
            result=inspect_image(path,title,ocr);prev=[json.loads(r[0]) for r in store.conn.execute('SELECT payload FROM image_checks')]
            result['duplicates']=duplicates(result,prev)
            with store.conn:store.conn.execute('INSERT INTO image_checks VALUES(?,?)',(uuid.uuid4().hex,json.dumps(result,ensure_ascii=False)))
            return result
        self.run_job(run,lambda result:self.put(self.image_text,json.dumps(result,ensure_ascii=False,indent=2)))
    def refresh_notices(self):
        self.notice_tree.delete(*self.notice_tree.get_children())
        for n in self.store.notifications():self.notice_tree.insert('','end',iid=str(n['id']),values=[n['at'],n['kind'],'已读' if n['read'] else '未读',n['message']])
    def read_notices(self):self.store.acknowledge();self.refresh_notices()
    def test_notification(self):
        ok,message=desktop_notify('闲鱼信息差雷达 Pro','这是一条本地通知测试；不是交易机会。',self.winfo_id())
        self.store.add_notification('通知测试',message);self.refresh_notices();self.status.set(message)
        if __import__('os').name=='nt':
            enabled=messagebox.askyesno('启用桌面提醒','是否启用导入/监控完成后的Windows桌面提醒？系统可能抑制显示，通知中心始终保留。',parent=self)
            self.store.set_setting('desktop_notifications',enabled)
    def toggle_theme(self):
        self.theme='深色' if self.theme=='浅色' else '浅色';self.store.set_setting('theme',self.theme);self._style()
        for name in ('detail','market_text','calc_text','image_text','settings_text'):
            getattr(self,name).configure(bg=self.colors['panel'],fg=self.colors['fg'])
    def backup(self):
        if self.busy:raise ValueError('请等待后台处理完成后备份')
        path=filedialog.asksaveasfilename(initialfile='SecondhandRadarPro-backup.sqlite3',defaultextension='.sqlite3',parent=self)
        if path:self.store.backup(path);self.status.set('完整数据库备份成功')
    def restore(self):
        if self.busy:raise ValueError('请等待后台任务完成')
        path=filedialog.askopenfilename(filetypes=[('SQLite备份','*.sqlite3 *.db')],parent=self)
        if path and messagebox.askyesno('恢复备份','恢复会覆盖当前库；恢复前自动保留副本。确认？',parent=self):self.store.restore(Path(path).resolve());self.worker_monitor=None;self.refresh()
    def clear_data(self):
        if self.busy:raise ValueError('请等待后台任务完成')
        if simpledialog.askstring('删除当前数据','输入 DELETE 删除当前库全部记录。会先在数据目录保留备份。',parent=self)=='DELETE':backup=self.store.clear();self.worker_monitor=None;self.refresh();messagebox.showinfo('已清空','已保留删除前备份：'+str(backup),parent=self)
    def open_data_dir(self):
        import os,subprocess
        if os.name=='nt':os.startfile(self.data_dir)
        else:subprocess.Popen(['xdg-open',str(self.data_dir)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    def shutdown(self):
        if self.busy and not messagebox.askyesno('退出','后台任务正在运行，退出会等待当前任务收尾。确认退出？',parent=self):return
        self.closed=True
        for timer in (getattr(self,'jobs_after',None),getattr(self,'monitor_after',None)):
            if timer:
                try:self.after_cancel(timer)
                except tk.TclError:pass
        def close_worker():
            if self.worker_store:self.worker_store.close()
        self.pool.submit(close_worker);self.pool.shutdown(wait=True)
        desktop_cleanup()
        self.store.close();self.destroy()


def main():
    import argparse
    parser=argparse.ArgumentParser(description='Secondhand Radar Pro')
    parser.add_argument('--demo',action='store_true',help='独立模拟数据演示库')
    parser.add_argument('--data-dir',type=Path,help='自定义本地数据目录')
    parser.add_argument('--smoke-test-output',type=Path,help=argparse.SUPPRESS)
    parser.add_argument('--import-html',type=Path,help=argparse.SUPPRESS)
    parser.add_argument('--verify-bundled-samples',action='store_true',help=argparse.SUPPRESS)
    parser.add_argument('--target-check-output',type=Path,help='使用临时数据库做本机启动检查并写出匿名 JSON')
    parser.add_argument('--check-saved-html',type=Path,help='仅在本机检查中测试用户保存的网页')
    args=parser.parse_args()
    if args.target_check_output:
        if args.demo or args.data_dir or args.smoke_test_output or args.import_html or args.verify_bundled_samples:
            parser.error('本机启动检查使用独立目录，不能与其它运行方式混用')
        from .acceptance import run_target_check
        raise SystemExit(run_target_check(args.target_check_output,args.check_saved_html))
    if args.check_saved_html:
        parser.error('--check-saved-html 需配合 --target-check-output 使用')
    if args.verify_bundled_samples:
        if not args.smoke_test_output or args.import_html or not args.data_dir:
            parser.error('内置模拟样本仅用于独立启动检查，不与外部网页混用')
        # Add the non-ASCII directory in Python. A batch file can be read in
        # an OEM code page instead of UTF-8 when its console is redirected.
        from tempfile import TemporaryDirectory
        args.data_dir.mkdir(parents=True,exist_ok=True)
        sandbox=TemporaryDirectory(prefix='中文检查库_',dir=args.data_dir)
        args.data_dir=Path(sandbox.name)
    if args.smoke_test_output and not args.data_dir:parser.error('构建冒烟验证必须指定隔离的--data-dir')
    if args.import_html and not args.smoke_test_output:parser.error('--import-html仅用于隔离构建验证，普通导入请用界面预览')
    app=App(args.data_dir,args.demo)
    if args.smoke_test_output:
        def smoke():
            from .build_smoke import exercise_app
            try:
                result=exercise_app(app,args.import_html,bundled=args.verify_bundled_samples)
                if args.verify_bundled_samples and result['imported_records']!=73:
                    raise RuntimeError('合成页面不完整')
                if args.verify_bundled_samples and '中文检查库' not in result['chinese_path']:
                    raise RuntimeError('独立程序的中文目录验证失败')
                result['bundled_samples']=args.verify_bundled_samples
            except Exception as error:
                import traceback
                result={'status':'FAILED','error':str(error),'traceback':traceback.format_exc()}
            args.smoke_test_output.parent.mkdir(parents=True,exist_ok=True)
            args.smoke_test_output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
            app.smoke_failed=result.get('status')!='PASSED'
            app.shutdown()
        app.after(250,smoke)
    try:
        app.mainloop()
    finally:
        if args.verify_bundled_samples:
            sandbox.cleanup()
    if args.smoke_test_output and getattr(app,'smoke_failed',True):
        raise SystemExit(1)


if __name__=='__main__':main()
