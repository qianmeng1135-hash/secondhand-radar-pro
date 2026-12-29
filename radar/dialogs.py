import json
import tkinter as tk
from tkinter import ttk,messagebox,filedialog
from .model import Listing,cents,yuan,now
from .ledger import COST_FIELDS


class Form(tk.Toplevel):
    def __init__(self,parent,title,fields,initial=None,size='740x690'):
        super().__init__(parent)
        self.title(title);self.geometry(size);self.transient(parent)
        self.result=None;self.values={};self.fields=fields
        self.protocol('WM_DELETE_WINDOW',self.destroy)
        box=ttk.Frame(self,padding=14);box.pack(fill='both',expand=True)
        canvas=tk.Canvas(box,highlightthickness=0)
        scroll=ttk.Scrollbar(box,orient='vertical',command=canvas.yview)
        canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right',fill='y');canvas.pack(fill='both',expand=True)
        frame=ttk.Frame(canvas);window=canvas.create_window((0,0),window=frame,anchor='nw')
        frame.bind('<Configure>',lambda e:canvas.configure(scrollregion=canvas.bbox('all')))
        canvas.bind('<Configure>',lambda e:canvas.itemconfigure(window,width=e.width))
        frame.columnconfigure(1,weight=1)
        initial=initial or {}
        for i,(key,label,kind) in enumerate(fields):
            ttk.Label(frame,text=label,wraplength=220).grid(row=i,column=0,sticky='w',padx=5,pady=5)
            value=initial.get(key,'')
            if kind=='bool':
                var=tk.BooleanVar(value=bool(value));w=ttk.Checkbutton(frame,variable=var)
            elif isinstance(kind,list):
                var=tk.StringVar(value=str(value or kind[0]));w=ttk.Combobox(frame,textvariable=var,values=kind,state='readonly')
            else:
                var=tk.StringVar(value=str(value if value is not None else ''));w=ttk.Entry(frame,textvariable=var)
            w.grid(row=i,column=1,sticky='ew',padx=5,pady=5);self.values[key]=var
        actions=ttk.Frame(self,padding=10);actions.pack(fill='x')
        ttk.Button(actions,text='取消',command=self.destroy).pack(side='right',padx=6)
        ttk.Button(actions,text='保存',command=self.accept).pack(side='right')
        self.grab_set();self.bind('<Escape>',lambda e:self.destroy())

    def accept(self):
        self.result={k:v.get() for k,v in self.values.items()};self.destroy()

    def show(self):
        self.wait_window();return self.result


LISTING_FIELDS=[('title','标题 *','text'),('platform','来源平台 *','text'),('url','商品原链接（HTTP/HTTPS）','text'),
 ('asking_price','挂牌价（元） *','money'),('brand','品牌（明确填写）','text'),('model','准确型号；不自动合并别名','text'),
 ('price_kind','价格性质',['挂牌价','挂牌快照','历史挂牌','未知性质','观察时间未知']),
 ('variant','版本/配置（含轴体/容量等）','text'),('condition','成色',['未知','全新','99新','95新','9新','8新','明显磨损']),
 ('completeness','配件完整性',['未知','完整','缺配件','裸机']),('category','类别（可自行新建）','text'),
 ('description','描述/故障/缺件/打包数量','text'),('region','地区','text'),('published_at','发布时间（ISO，可空）','text'),
 ('collected_at','采集/排序时间（网页观察时间另行记录）','text'),('seller_id','公开卖家标识（可空，不填手机号）','text'),
 ('external_id','平台商品ID（可空）','text'),('state','商品状态',['在售','已售','未知','下架']),
 ('negotiated_price','卖家明确议价（元，可空）','money'),('new_price','新品参考价（元，可空）','money'),
 ('sold_price','已核验真实成交价（元，可空）','money'),('sold_at','真实成交时间（ISO，可空）','text'),
 ('evidence_kind','成交证据类型',['','订单凭证','收款凭证','官方逐笔成交']),('evidence','证据位置/URL/本地凭证说明','text'),
 ('transaction_id','成交标识（跨导入去重）','text'),('verifier','证据核验人（软件不自动验证）','text'),
 ('evidence_verified','我已人工核验成交凭证','bool'),('source_trust','来源可信度（0–100，主观）','number'),
 ('item_checked','我已核验实物型号、功能及配件','bool'),('holding_days','有证据的持有天数（可空）','number'),
 ('notes','备注/新品价格来源','text')]


def listing_dialog(parent,item=None,demo=False):
    data=item.export() if item else {'platform':'闲鱼','collected_at':now(),'source_trust':30}
    while True:
        raw=Form(parent,'编辑商品与价格证据' if item else '录入真实观察 · 不代表成交',LISTING_FIELDS,data).show()
        if raw is None:return None
        # The form does not expose provenance/image fields; retain them on edit.
        if item:raw={**item.export(),**raw}
        raw['is_demo']=demo
        try:
            result=Listing.from_dict(raw)
            if item and not item.external_id and not raw.get('external_id') and result.url==item.url:
                # A pre-v2.0.3 URL-keyed entry must retain its original key on edit.
                result.external_id=''
            return result
        except (ValueError,TypeError) as e:
            messagebox.showerror('尚未保存',str(e),parent=parent);data=raw


TASK_FIELDS=[('name','任务名称 *','text'),('keywords','关键词（逗号分隔，任一命中）','text'),
 ('models','准确型号/别名（逗号分隔）','text'),('brand','品牌（可空）','text'),('category','类别（可空）','text'),
 ('region','地区（可空）','text'),('min_price','最低挂牌价（元）','money'),('max_price','最高挂牌价（元）','money'),
 ('state','商品状态',['在售','全部','已售','未知','下架']),('max_age_hours','发布时间范围（小时，0不限）','number'),
 ('exclude','排除关键词（逗号分隔）','text'),('min_profit','最低保守利润（元）','money'),
 ('max_loss','最大可承受损失（元）','money'),('frequency','本地文件检查间隔（秒，≥60）','number'),
 ('source_path','用户提供的CSV/JSON完整路径（可空）','text'),('enabled','启用本地文件检查/任务筛选','bool')]


def task_dialog(parent,task=None):
    data=dict(task or {'min_price':'0','max_price':'200','min_profit':'30','max_loss':'100','frequency':300,'max_age_hours':0,'enabled':True})
    if task:
        for k in ('min_price','max_price','min_profit','max_loss'):data[k]=yuan(task.get(k,0))
    while True:
        raw=Form(parent,'监控任务 · 只检查用户提供的本地文件',TASK_FIELDS,data).show()
        if raw is None:return None
        original=dict(raw)
        try:
            if not raw['name'].strip():raise ValueError('请填写名称')
            for k in ('min_price','max_price','min_profit','max_loss'):raw[k]=cents(raw[k])
            raw['frequency']=int(raw['frequency']);raw['max_age_hours']=int(raw['max_age_hours'])
            if raw['frequency']<60 or raw['max_age_hours']<0:raise ValueError('间隔至少60秒，发布时间范围不得为负')
            if raw['min_price']>raw['max_price']:raise ValueError('最低价不能大于最高价')
            if task:raw['id']=task['id']
            return raw
        except (ValueError,TypeError) as e:
            messagebox.showerror('任务格式错误',str(e),parent=parent);data=original


def text_dialog(parent,title,text='',editable=True):
    win=tk.Toplevel(parent);win.title(title);win.geometry('840x680');win.transient(parent)
    result=[]
    body=ttk.Frame(win,padding=12);body.pack(fill='both',expand=True)
    t=tk.Text(body,wrap='word',font=('Microsoft YaHei UI',10),undo=True)
    scroll=ttk.Scrollbar(body,command=t.yview);t.configure(yscrollcommand=scroll.set)
    scroll.pack(side='right',fill='y');t.pack(fill='both',expand=True);t.insert('1.0',text)
    if not editable:t.configure(state='disabled')
    if editable:
        def accept():result.append(t.get('1.0','end-1c'));win.destroy()
        ttk.Button(win,text='确认导入',command=accept).pack(pady=10)
    else:ttk.Button(win,text='关闭',command=win.destroy).pack(pady=10)
    win.grab_set();parent.wait_window(win)
    return result[0] if result else None


def preview_import(parent,summary):
    win=tk.Toplevel(parent);win.title('浏览器导入预览 · 仅写入本地观察库');win.geometry('980x680');win.transient(parent)
    result=[];body=ttk.Frame(win,padding=12);body.pack(fill='both',expand=True)
    t=tk.Text(body,wrap='word',font=('Microsoft YaHei UI',10),padx=10,pady=10)
    scroll=ttk.Scrollbar(body,command=t.yview);t.configure(yscrollcommand=scroll.set)
    scroll.pack(side='right',fill='y');t.pack(fill='both',expand=True);t.insert('1.0',summary);t.configure(state='disabled')
    bar=ttk.Frame(win,padding=10);bar.pack(fill='x')
    def accept():result.append(True);win.destroy()
    ttk.Button(bar,text='确认批量导入',command=accept).pack(side='right',padx=8)
    ttk.Button(bar,text='取消',command=win.destroy).pack(side='right')
    win.grab_set();parent.wait_window(win);return bool(result)


def confirm_browser_observation(parent,name,saved_at='',suggested_at=''):
    from .model import explicit_time
    initial={'confirmed':False,'observed_at':suggested_at}
    label=('我确认下方为实际看到网页的时间\n'+name+'\n文件保存时间（mtime）\n'+
           (saved_at or '无文件 / 剪贴板')+'\n复制、解压会改变 mtime。未勾选时按观察时间未知导入。'
           + ('\n预填值来自快照自述，请先核对。' if suggested_at else ''))
    while True:
        response=Form(parent,'确认网页观察时间 · 保存后仍需预览确认',
            [('confirmed',label,'bool'),('observed_at','观察时间（带时区）\n例 2026-01-02T15:30:00+08:00','text')],
            initial,size='820x475').show()
        if not response or not response['confirmed']:
            return response
        try:
            response['observed_at']=response['observed_at'].strip()
            explicit_time(response['observed_at'])
            return response
        except ValueError as error:
            initial=response
            messagebox.showerror('请核对观察时间',str(error),parent=parent)


TRADE_FIELDS=[('title','商品','text'),('mode','记录类型',['模拟','实际']),('at','假设买入/实际记录时间（ISO）','text'),('buy_price','买入价（元）','money'),
 ('sale_price','模拟/实际卖价（元）','money'),('cash_received','实际已到账货款（元）','money'),
 ('buy_shipping','买入运费','money'),('sell_shipping','卖出运费','money'),('packaging','包装','money'),
 ('testing','检测','money'),('repair','维修','money'),('other','其他实际成本','money'),
 ('platform_fee','实际平台费（不自动估算）','money'),('refund_loss','退款/售后额外损失','money'),
 ('closed','模拟已结束 / 实际交易已结算','bool'),('cash_evidence','实际付款/到账凭证说明（本地保存）','text'),
 ('exit_verified','模拟退出机会有真实市场证据','bool'),('exit_evidence','退出机会证据（不是模拟成交）','text'),
 ('followup_price','后续市场观察价/日期/来源','text'),('notes','备注','text')]


def trade_dialog(parent,item=None,trade=None):
    from .ledger import validate_trade
    data=dict(trade or {'title':item.title if item else '', 'mode':'模拟','at':now(),
               'buy_price':yuan(item.asking_price) if item else '0'})
    for key in ('buy_price','sale_price','cash_received',*COST_FIELDS):
        if trade:data[key]=yuan(data.get(key,0))
        else:data.setdefault(key,'0')
    while True:
        raw=Form(parent,'交易记录 · 只记账，不执行交易',TRADE_FIELDS,data).show()
        if raw is None:return None
        original=dict(raw)
        try:
            for key in ('buy_price','sale_price','cash_received',*COST_FIELDS):raw[key]=cents(raw[key])
            if trade:raw.update(id=trade['id'])
            return validate_trade(raw)
        except (ValueError,TypeError) as e:
            messagebox.showerror('记录格式错误',str(e),parent=parent)
            data=original
