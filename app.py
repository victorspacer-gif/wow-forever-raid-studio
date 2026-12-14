"""Auto_tool-inspired native desktop interface for local CLA/RPB exports."""
import logging
import os
from pathlib import Path
import queue
import re
from string import ascii_uppercase
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

HERE = Path(__file__).resolve().parent
if (HERE/'exporter').is_dir():
    sys.path.insert(0,str(HERE/'exporter'))
from report_merge import MAX_MERGE_REPORTS
from service import generate, inspect_pair, inspect_single, make_request

BG,PANEL,FG,MUTED = '#1a1a1a','#252525','#e8e8e8','#a5a5a5'
BLUE,TEAL,GREEN,ORANGE,RED,PURPLE = '#0a84ff','#5ac8fa','#30d158','#ff9f0a','#ff6861','#bf5af2'
BORDER,FIELD,INK = '#3b3b3b','#141414','#141414'
UI_FONT = 'Segoe UI' if sys.platform=='win32' else 'Helvetica' if sys.platform=='darwin' else 'DejaVu Sans'
MONO_FONT = 'Consolas' if sys.platform=='win32' else 'Menlo' if sys.platform=='darwin' else 'DejaVu Sans Mono'
BODY,BOLD,SMALL,MONO,TITLE = (UI_FONT,10),(UI_FONT,10,'bold'),(UI_FONT,9),(MONO_FONT,10),(UI_FONT,17,'bold')
FULL_REPORT = 'Full report (all fights)'
INDEPENDENT, SPLIT_NIGHT, ALL_FIGHTS = 'independent', 'split_night', 'all_fights'


def app_home():
    if sys.platform=='win32':
        return Path(os.environ.get('LOCALAPPDATA') or Path.home()/'AppData'/'Local')/'WoW Forever Raid Studio'
    if sys.platform=='darwin':
        return Path.home()/'Library'/'Application Support'/'WoW Forever Raid Studio'
    return Path(os.environ.get('XDG_DATA_HOME') or Path.home()/'.local'/'share')/'wow-forever-raid-studio'


def safe_message(text,key):
    value=str(text)
    if key:
        value=value.replace(key,'[redacted]')
    return re.sub(r'(?i)(api_key=)[^&\s]+',r'\1[redacted]',value)


class RaidStudio:
    def __init__(self,root):
        self.root=root
        self.busy=False
        self.events=queue.Queue()
        self.matches=[]
        self.single_zones=[]
        self.lookup_revisions={'single_lookup':0,'match':0}
        self.lookup_status=None
        self.results=()
        self.key=tk.StringVar(root)
        self.offline=tk.BooleanVar(root)
        self.refresh=tk.BooleanVar(root)
        self.cache=tk.StringVar(root,value=str(app_home()/'cache'))
        self.output=tk.StringVar(root,value=str(app_home()/'outputs'))
        self.single=tk.StringVar(root)
        self.first_merge=tk.StringVar(root)
        self.second_merge=tk.StringVar(root)
        self.extra_reports=[]
        self.merge_mode=tk.StringVar(root,value=INDEPENDENT)
        self.common_bosses_only=tk.BooleanVar(root,value=False)
        self.status=tk.StringVar(root,value='Ready')
        self.match_detail=tk.StringVar(root)
        self._build()
        access=(self.key,self.cache,self.offline,self.refresh)
        for field in (self.single,*access):
            field.trace_add('write',self._clear_single_zones)
        for field in (self.first_merge,self.second_merge,self.merge_mode,*access):
            field.trace_add('write',self._clear_match)
        self._select()
        root.after(75,self._poll)
        root.protocol('WM_DELETE_WINDOW',self._close)

    def _label(self,parent,text='',*,bg=PANEL,color=FG,font=BODY,**kwargs):
        return tk.Label(parent,text=text,bg=bg,fg=color,font=font,anchor='w',**kwargs)

    def _button(self,parent,text,command,color=BLUE):
        return tk.Button(parent,text=text,command=command,bg=color,fg=INK,activebackground=color,
                         activeforeground=INK,disabledforeground='#737373',font=BOLD,bd=0,padx=13,pady=7,
                         highlightthickness=1,highlightbackground=PANEL,highlightcolor=TEAL,cursor='hand2')

    def _card(self,parent,title,note=None):
        card=tk.Frame(parent,bg=PANEL,highlightthickness=1,highlightbackground=BORDER)
        card.pack(fill='x',pady=(0,9),ipadx=6,ipady=5)
        self._label(card,title,font=BOLD,color=TEAL).pack(fill='x',padx=12,pady=(5,3))
        if note:
            label=self._label(card,note,color=MUTED,font=SMALL,wraplength=900,justify='left')
            label.pack(fill='x',padx=12,pady=(0,6))
            def wrap(event):
                width=max(1,event.width-4)
                if int(label.cget('wraplength'))!=width:
                    label.configure(wraplength=width)
            label.bind('<Configure>',wrap)
        return card

    def _field(self,parent,label,var,*,secret=False,browse=False,remove=None):
        row=tk.Frame(parent,bg=PANEL)
        row.pack(fill='x',padx=12,pady=(1,5))
        self._label(row,label,font=BOLD,width=23).pack(side='left',padx=(0,6))
        if remove is not None:
            self._button(row,'Remove',remove,TEAL).pack(side='right',padx=(7,0))
        entry=tk.Entry(row,textvariable=var,show='•' if secret else '',bg=FIELD,fg=FG,insertbackground=FG,
                       selectbackground=BLUE,selectforeground=INK,font=MONO,bd=0,relief='flat',
                       highlightthickness=1,highlightbackground=BORDER,highlightcolor=TEAL)
        entry.pack(side='left',fill='x',expand=True,ipady=6)
        if browse:
            self._button(row,'Browse…',lambda:self._choose(var),TEAL).pack(side='left',padx=(7,0))
        if secret:
            self.reveal=self._button(row,'Show',self._toggle_key,TEAL)
            self.reveal.pack(side='left',padx=(7,0))
        return entry

    def _build(self):
        r=self.root
        r.title('WoW Forever · Raid Studio')
        r.configure(bg=BG)
        r.geometry('1040x790')
        r.minsize(850,710)
        style=ttk.Style(r)
        style.theme_use('clam')
        style.configure('TNotebook',background=BG,borderwidth=0)
        style.configure('TNotebook.Tab',background=PANEL,foreground=MUTED,font=BOLD,padding=(16,8))
        style.map('TNotebook.Tab',background=[('selected','#303030')],foreground=[('selected',TEAL)])
        style.configure('Treeview',background=FIELD,fieldbackground=FIELD,foreground=FG,rowheight=29,borderwidth=0,font=BODY)
        style.configure('Treeview.Heading',background=PANEL,foreground=FG,font=SMALL)
        style.map('Treeview',background=[('selected',BLUE)],foreground=[('selected',INK)])
        style.configure('TProgressbar',background=TEAL,troughcolor=PANEL,borderwidth=0)
        head=tk.Frame(r,bg=PANEL,padx=18,pady=12)
        head.pack(fill='x')
        self._label(head,'WOW FOREVER  /  RAID STUDIO',font=TITLE).pack(side='left')
        self._label(head,'CLA + RPB  ·  LOCAL EXPORT',color=TEAL,font=BOLD).pack(side='right')
        statusbar=tk.Frame(r,bg=BG)
        statusbar.pack(fill='x',padx=16,pady=(8,5))
        self.status_label=self._label(statusbar,bg=BG,color=TEAL,font=BOLD,textvariable=self.status,wraplength=720,justify='left')
        self.status_label.pack(side='left',fill='x',expand=True)
        self.bar=ttk.Progressbar(statusbar,mode='indeterminate',length=135)
        self.bar.pack(side='right',padx=(12,0))
        outer=tk.Frame(r,bg=BG)
        outer.pack(fill='both',expand=True,padx=16,pady=(0,10))
        connection=self._card(outer,'WARCRAFT LOGS ACCESS')
        self.key_entry=self._field(connection,'v1 API key',self.key,secret=True)
        modes=tk.Frame(connection,bg=PANEL)
        modes.pack(fill='x',padx=12,pady=(1,2))
        for label,var,other in (('Offline / cache only',self.offline,self.refresh),('Force refresh',self.refresh,self.offline)):
            check=tk.Checkbutton(modes,text=label,variable=var,bg=PANEL,fg=FG,activebackground=PANEL,
                                 activeforeground=FG,selectcolor=FIELD,font=SMALL,
                                 command=lambda v=var,o=other:o.set(False) if v.get() else None)
            check.pack(side='left',padx=(0,14))
        self._label(modes,'Key is session-only; not saved to disk.',color=MUTED,font=SMALL).pack(side='right')
        self.tabs=ttk.Notebook(outer)
        self.tabs.pack(fill='both',expand=True)
        self.single_tab,self.merge_tab,self.folders_tab,self.log_tab=[tk.Frame(self.tabs,bg=BG) for _ in range(4)]
        for view,title in zip((self.single_tab,self.merge_tab,self.folders_tab,self.log_tab),
                              ('Single report','Merge reports','Folders','Activity log')):
            self.tabs.add(view,text=title)
        self._single_view()
        self._merge_view()
        f=self._card(self.folders_tab,'LOCAL FILES','These locations can be changed for this session. Only completed report JSON caches and Excel files are saved there.')
        self._field(f,'Cache folder',self.cache,browse=True)
        self._field(f,'Output folder',self.output,browse=True)
        self._button(f,'Open output folder',lambda:self._open(Path(self.output.get()).expanduser()),TEAL).pack(anchor='e',padx=12,pady=5)
        self.log=tk.Text(self.log_tab,bg=FIELD,fg=FG,font=MONO,wrap='word',state='disabled',bd=0,padx=12,pady=10)
        scroll=ttk.Scrollbar(self.log_tab,orient='vertical',command=self.log.yview)
        self.log.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right',fill='y',pady=8)
        self.log.pack(fill='both',expand=True,pady=8)
        self._log('Ready. Paste a Warcraft Logs report link or its 16-character ID.')
        out=tk.Frame(r,bg=PANEL,padx=16,pady=8)
        out.pack(fill='x',side='bottom')
        self.result_text=self._label(out,'WORKBOOKS  ·  No files generated',font=SMALL,color=MUTED)
        self.result_text.pack(side='left',fill='x',expand=True)
        self.open_folder=self._button(out,'Folder',lambda:self._open(self.results[0].parent),TEAL)
        self.open_cla=self._button(out,'Open CLA',lambda:self._open(self.results[1]),GREEN)
        self.open_rpb=self._button(out,'Open RPB',lambda:self._open(self.results[0]),BLUE)
        for b in (self.open_folder,self.open_rpb,self.open_cla):
            b.configure(state='disabled')
            b.pack(side='right',padx=(6,0))
        self.single_entry.focus_set()

    def _single_view(self):
        self.single_tab.configure(padx=2,pady=9)
        card=self._card(self.single_tab,'REPORT INPUT','Paste a full Warcraft Logs link or a 16-character ID. Bare IDs use WoW Forever; use a full URL for another supported branch.')
        self.single_entry=self._field(card,'Report URL / ID',self.single)
        self.single_entry.bind('<Return>',lambda _:self._run_single())
        scope=tk.Frame(card,bg=PANEL)
        scope.pack(fill='x',padx=12,pady=(1,5))
        self._label(scope,'Export scope',font=BOLD,width=23).pack(side='left',padx=(0,6))
        self.single_zone_box=ttk.Combobox(scope,state='readonly',values=(FULL_REPORT,))
        self.single_zone_box.current(0)
        self.single_zone_box.pack(side='left',fill='x',expand=True)
        self.single_lookup_button=self._button(scope,'Look up zones',self._run_single_lookup,BLUE)
        self.single_lookup_button.pack(side='left',padx=(7,0))
        self.single_button=self._button(card,'Generate CLA + RPB',self._run_single,GREEN)
        self.single_button.pack(anchor='e',padx=12,pady=(0,5))
        help_card=self._card(self.single_tab,'GENERATES TWO EXCEL WORKBOOKS',
                    'CLA: raid validation, gear, enchants, prep and timeline.  RPB: role totals, observed casts and consumable use. Both default to the full report and ignore URL fight filters. Look up zones to export only one numeric fight-zone ID.')
        self._label(help_card,'Use Merge reports to combine separate logs.',color=MUTED,font=SMALL).pack(fill='x',padx=12,pady=(0,7))

    def _merge_view(self):
        self.merge_tab.configure(padx=2,pady=8)
        card=self._card(self.merge_tab,'MERGE INPUTS','Same-team logs: enter reports from earliest to latest, all from WoW Forever or all from TBC Classic (use full TBC URLs). Independent teams: Forever only.')
        self._field(card,'Report A',self.first_merge)
        self._field(card,'Report B',self.second_merge)
        modes=tk.Frame(card,bg=PANEL)
        modes.pack(fill='x',padx=12,pady=(1,4))
        for text,mode in (('Independent teams',INDEPENDENT),('Split-night (same team)',SPLIT_NIGHT),('Same team (all fights)',ALL_FIGHTS)):
            tk.Radiobutton(modes,text=text,variable=self.merge_mode,value=mode,bg=PANEL,fg=FG,
                           activebackground=PANEL,activeforeground=FG,selectcolor=FIELD,font=SMALL,
                           highlightthickness=0).pack(side='left',padx=(0,12))
        buttons=tk.Frame(card,bg=PANEL)
        buttons.pack(fill='x',padx=12,pady=(2,4))
        self.match_button=self._button(buttons,'Look up shared zones',self._run_match,BLUE)
        self.merge_button=self._button(buttons,'Generate combined CLA + RPB',self._run_merge,GREEN)
        buttons.columnconfigure(2,weight=1)
        self.match_button.grid(row=0,column=0,sticky='w')
        self.merge_button.grid(row=0,column=2,sticky='e')
        self.add_report_button=self._button(buttons,'+ Add report',self._add_report,BLUE)
        self.add_report_button.grid(row=0,column=1,sticky='w',padx=(12,0))
        self.extra_notice=self._label(buttons,'Extra reports are kept for the same-team modes and not included in this mode.',
                                     color=ORANGE,font=SMALL)
        self.extra_notice.grid(row=1,column=0,columnspan=3,sticky='w',pady=(4,0))
        self.common_bosses_button=tk.Checkbutton(
            buttons,text='Shared bosses only',variable=self.common_bosses_only,command=self._select,
            bg=PANEL,fg=FG,activebackground=PANEL,activeforeground=FG,selectcolor=FIELD,
            highlightthickness=0,font=SMALL)
        self.common_bosses_button.grid(row=0,column=1,padx=(12,0))
        self.extra_list=tk.Frame(card,bg=PANEL)
        self.extra_canvas=tk.Canvas(self.extra_list,bg=PANEL,highlightthickness=0,height=1)
        scroll=ttk.Scrollbar(self.extra_list,orient='vertical',command=self.extra_canvas.yview)
        self.extra_canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right',fill='y')
        self.extra_canvas.pack(side='left',fill='both',expand=True)
        self.extra_rows=tk.Frame(self.extra_canvas,bg=PANEL)
        window=self.extra_canvas.create_window(0,0,anchor='nw',window=self.extra_rows)
        self.extra_canvas.bind('<Configure>',lambda event:self.extra_canvas.itemconfigure(window,width=event.width))
        self.extra_rows.bind('<Configure>',self._size_extra_list)
        self.match_card=grid=tk.Frame(self.merge_tab,bg=PANEL,highlightthickness=1,highlightbackground=BORDER)
        grid.pack(fill='both',expand=True)
        self._label(grid,'SHARED RAID ZONES',font=BOLD,color=TEAL).pack(fill='x',padx=12,pady=(5,3))
        detail=self._label(grid,textvariable=self.match_detail,font=SMALL,color=MUTED,wraplength=880,justify='left')
        detail.pack(side='bottom',fill='x',padx=12,pady=(1,6))
        detail.bind('<Configure>',lambda event:detail.configure(wraplength=max(1,event.width-4)))
        cols={'zone':('Matching raid / zone names',325),'id':('Fight-zone ID',109),'a':('A boss pulls',91),
              'b':('B boss pulls',91),'enc':('Shared bosses',125),'pulls':('Total boss pulls',124)}
        table_wrap=tk.Frame(grid,bg=PANEL)
        table_wrap.pack(fill='both',expand=True,padx=12,pady=(0,3))
        self.table=ttk.Treeview(table_wrap,show='headings',columns=tuple(cols),displaycolumns=('zone','id','a','b','enc'),
                               height=3,selectmode='browse')
        for key,(title,width) in cols.items():
            self.table.heading(key,text=title)
            self.table.column(key,width=width,anchor='w' if key=='zone' else 'center',stretch=key=='zone')
        scrollbar=ttk.Scrollbar(table_wrap,orient='vertical',command=self.table.yview)
        self.table.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side='right',fill='y')
        self.table.pack(side='left',fill='both',expand=True)
        self.table.bind('<<TreeviewSelect>>',self._select)

    def _size_extra_list(self,event):
        # Leave room for zone rows and the per-report totals at the minimum window height.
        self.extra_canvas.configure(height=min(event.height,72),scrollregion=(0,0,event.width,event.height))

    def _show_extra_row(self,row):
        canvas=self.extra_canvas
        top,bottom=row.winfo_y(),row.winfo_y()+row.winfo_height()
        visible_top,visible_bottom=canvas.canvasy(0),canvas.canvasy(canvas.winfo_height())
        height=self.extra_rows.winfo_height()
        if top<visible_top:
            canvas.yview_moveto(top/height)
        elif bottom>visible_bottom:
            canvas.yview_moveto((bottom-canvas.winfo_height())/height)

    def _add_report(self):
        index=len(self.extra_reports)+2
        if self.merge_mode.get()==INDEPENDENT or index>=MAX_MERGE_REPORTS:
            return
        var=tk.StringVar(self.root)
        entry=self._field(self.extra_rows,f'Report {ascii_uppercase[index]}',var,
                          remove=lambda:self._remove_report(entry))
        row=entry.master
        for widget in row.winfo_children():
            widget.bind('<FocusIn>',lambda _:self._show_extra_row(row))
        self.extra_reports.append((var,entry))
        var.trace_add('write',self._clear_match)
        self._clear_match()
        self.root.update_idletasks()
        self.extra_canvas.yview_moveto(1)
        entry.focus_set()

    def _remove_report(self,entry):
        self.extra_reports=[(var,field) for var,field in self.extra_reports if field!=entry]
        entry.master.destroy()
        for index,(_,field) in enumerate(self.extra_reports,2):
            field.master.winfo_children()[0].configure(text=f'Report {ascii_uppercase[index]}')
        self._clear_match()

    def _toggle_key(self):
        masked=bool(self.key_entry.cget('show'))
        self.key_entry.configure(show='' if masked else '•')
        self.reveal.configure(text='Hide' if masked else 'Show')

    def _choose(self,var):
        folder=filedialog.askdirectory(parent=self.root,initialdir=var.get() if Path(var.get()).is_dir() else str(Path.home()))
        if folder:
            var.set(folder)

    def _open(self,path):
        try:
            if not path.exists():
                raise OSError('The selected file or folder does not exist yet.')
            if sys.platform=='win32':
                os.startfile(str(path))
            else:
                subprocess.Popen(['open' if sys.platform=='darwin' else 'xdg-open',str(path)])
        except OSError as exc:
            self._state(str(exc),RED)

    def _log(self,text):
        self.log.configure(state='normal')
        self.log.insert('end',text+'\n')
        if int(self.log.index('end-1c').split('.')[0])>450:
            self.log.delete('1.0','101.0')
        self.log.see('end')
        self.log.configure(state='disabled')

    def _state(self,text,color=TEAL,*,lookup=None):
        self.lookup_status=lookup
        self.status.set(text)
        self.status_label.configure(fg=color)
        self._log(text)

    def _clear_match(self,*_):
        self.lookup_revisions['match']+=1
        if self.lookup_status=='match':
            self._state('Shared-zone choices cleared.')
        self.matches=[]
        self.table.delete(*self.table.get_children())
        self.table.configure(displaycolumns=('zone','id','a','b','enc'))
        self._select()

    def _selected_match(self):
        pick=self.table.selection()
        return next((m for m in self.matches if pick and str(m.id)==pick[0]),None)

    def _select(self,_=None):
        mode=self.merge_mode.get()
        independent=mode==INDEPENDENT
        if independent:
            self.common_bosses_button.grid()
            self.add_report_button.grid_remove()
        else:
            self.common_bosses_button.grid_remove()
            self.add_report_button.grid()
            self.add_report_button.configure(state='disabled' if len(self.extra_reports)+2>=MAX_MERGE_REPORTS else 'normal')
        if self.extra_reports and not independent:
            self.extra_list.pack(fill='x',padx=(0,12),pady=(0,4))
        else:
            self.extra_list.pack_forget()
        if independent and self.extra_reports:
            self.extra_notice.grid()
        else:
            self.extra_notice.grid_remove()

        selected=self._selected_match()
        counts=''
        if selected and len(selected.fights)>2:
            per_report=' · '.join(f'{label} {fights}/{pulls}' for label,fights,pulls in
                                  zip(ascii_uppercase,selected.fights,selected.pulls))
            counts=f'Fights/boss pulls by report: {per_report}. '
        if mode==ALL_FIGHTS:
            ready=self.first_merge.get().strip() and self.second_merge.get().strip()
            self.merge_button.configure(state='normal' if not self.busy and ready else 'disabled')
            self.match_detail.set(counts+'Lookup is optional and does not limit the export: all fights are included. '
                                  'Use Split-night for overlapping recordings.')
            return
        reduced=independent and self.common_bosses_only.get()
        scope_valid=selected and (not reduced or selected.common_encounters)
        self.merge_button.configure(state='normal' if not self.busy and scope_valid else 'disabled')
        if selected and reduced:
            count=len(selected.common_encounters)
            self.match_detail.set(f'Reduced scope: {count} shared boss encounter(s). Keeps all their pulls; excludes trash and other bosses.' if count else
                                  'No shared boss encounters. Uncheck Shared bosses only to export the full selected zone.')
        elif selected and not independent:
            self.match_detail.set((counts or f'Log A: {selected.fights[0]} fights · Log B: {selected.fights[1]} fights. ')+
                                  'Counts are before deduplication; matching recordings count once.')
        elif selected:
            self.match_detail.set(f'Full selected zone: A {selected.fights[0]} fights + B {selected.fights[1]} fights, including trash and bosses found in only one report.')
        elif independent:
            self.match_detail.set('Look up zones shared by the two teams, then select a numeric fight-zone ID.')
        else:
            prompt='Select a zone shared by all reports.' if self.matches else 'Look up zones shared by all reports.'
            self.match_detail.set(f'{prompt} '
                                  'Logs can have different bosses; duplicate pulls count once.')

    def _request(self,merge):
        if merge and not self.second_merge.get().strip():
            raise ValueError('Enter both report URLs or IDs.')
        if not (self.cache.get().strip() and self.output.get().strip()):
            raise ValueError('Set both folders under the Folders tab.')
        additional=()
        if merge and self.merge_mode.get()!=INDEPENDENT:
            additional=tuple(text for var,_ in self.extra_reports if (text:=var.get().strip()))
        return make_request(self.first_merge.get() if merge else self.single.get(),
                            self.second_merge.get() if merge else '',self.key.get(),self.offline.get(),
                            self.refresh.get(),self.cache.get(),self.output.get(),additional_reports=additional)

    def _run_single(self):
        pick=self.single_zone_box.current()
        if pick<0:
            self._state('Choose Full report or look up zones and select one before exporting.',ORANGE)
            return
        self._launch('export',False,self.single_zones[pick-1].id if pick>0 else None)

    def _clear_single_zones(self,*_):
        self.lookup_revisions['single_lookup']+=1
        needs_choice=self.single_zone_box.current()!=0
        self.single_zones=[]
        self.single_zone_box.configure(values=(FULL_REPORT,))
        if needs_choice:
            self.single_zone_box.set('')
            self._state('Zone choice cleared. Choose Full report or look up zones again.',ORANGE)
        else:
            self.single_zone_box.current(0)

    def _run_single_lookup(self):
        if not self.busy:
            self._clear_single_zones()
            self._launch('single_lookup',False)

    def _run_match(self):
        if not self.busy:
            self._clear_match()
            self._launch('match',True)

    def _run_merge(self):
        if self.merge_mode.get()==ALL_FIGHTS:
            self._launch('export',True)
            return
        selected=self._selected_match()
        if selected and (not self.common_bosses_only.get() or self.merge_mode.get()!=INDEPENDENT or selected.common_encounters):
            self._launch('export',True,selected.id)

    def _launch(self,kind,merge,zone=None):
        if self.busy:
            return
        try:
            request=self._request(merge)
        except ValueError as exc:
            self._state(safe_message(exc,self.key.get().strip()),RED)
            return
        self.busy=True
        self.bar.start(12)
        for button in (self.single_button,self.single_lookup_button,self.match_button,self.merge_button):
            button.configure(state='disabled')
        self._state({'match':'Finding shared raid zones…','single_lookup':'Looking up raid zones…'}.get(kind,'Preparing export…'),ORANGE)
        key=request.key
        revision=self.lookup_revisions.get(kind)
        same_team=merge and self.merge_mode.get()!=INDEPENDENT
        reduced=merge and not same_team and self.common_bosses_only.get()
        events=self.events
        def progress(text):
            events.put(('progress',kind,revision,safe_message(text,key)))
        class ApiProgress(logging.Handler):
            def emit(self,record):
                if record.thread==worker_id:
                    progress(record.getMessage())
        def worker():
            nonlocal worker_id
            worker_id=threading.get_ident()
            logger=logging.getLogger()
            previous=logger.level
            logger.setLevel(logging.INFO)
            handler=ApiProgress()
            logger.addHandler(handler)
            try:
                if kind=='match':
                    value=inspect_pair(request,progress,same_team=same_team)
                elif kind=='single_lookup':
                    value=inspect_single(request,progress)
                else:
                    value=generate(request,zone,progress,common_bosses_only=reduced,same_team=same_team)
                outcome='done'
            except Exception as exc:
                outcome,value='error',safe_message(exc,key)
            finally:
                logger.removeHandler(handler)
                logger.setLevel(previous)
            events.put((outcome,kind,revision,value))
        worker_id=None
        threading.Thread(target=worker,daemon=True,name='raid-report-job').start()

    def _poll(self):
        try:
            while True:
                event,kind,revision,data=self.events.get_nowait()
                stale=revision!=self.lookup_revisions.get(kind)
                if event=='progress':
                    if not stale:
                        self._state(data,ORANGE)
                    continue
                self.busy=False
                self.bar.stop()
                self.bar.configure(value=0)
                for b in (self.single_button,self.single_lookup_button,self.match_button):
                    b.configure(state='normal')
                if stale:
                    self._state('Lookup discarded because the inputs changed.',ORANGE)
                elif event=='error':
                    self._state(data,RED,lookup=kind if revision is not None else None)
                elif kind=='match':
                    self._display_matches(data)
                elif kind=='single_lookup':
                    self._display_single_zones(data)
                elif kind=='export':
                    self.results=data
                    for b in (self.open_folder,self.open_rpb,self.open_cla):
                        b.configure(state='normal')
                    self.result_text.configure(text='WORKBOOKS  ·  CLA and RPB ready',fg=GREEN)
                    self._state('Success — both Excel workbooks were written.',GREEN)
                    for p in self.results:
                        self._log(str(p))
                self._select()
        except queue.Empty:
            pass
        self.root.after(75,self._poll)

    def _display_single_zones(self,value):
        needs_choice=self.single_zone_box.current()<0
        self.single_zones,_=value
        values=[f"Zone {m.id}  ·  {' / '.join(m.names)}  ·  {m.fights[0]} fights ({m.pulls[0]} boss pulls)" for m in self.single_zones]
        self.single_zone_box.configure(values=(FULL_REPORT,*values))
        if not needs_choice:
            self.single_zone_box.current(0)
        if values:
            self._state(f'{len(values)} raid zone(s) found. Choose a zone or Full report.',GREEN,lookup='single_lookup')
        else:
            self._state('No raid zones found. Full report is still available.',ORANGE,lookup='single_lookup')

    def _display_matches(self,value):
        self.matches,_=value
        if not self.matches:
            self._state('No shared numeric fight-zone IDs found.',ORANGE,lookup='match')
            return
        if len(self.matches[0].pulls)>2:
            self.table.configure(displaycolumns=('zone','id','pulls','enc'))
        for m in self.matches:
            self.table.insert('','end',iid=str(m.id),values=(' / '.join(m.names),m.id,*m.pulls[:2],
                                                           len(m.common_encounters),sum(m.pulls)))
        if self.merge_mode.get()!=SPLIT_NIGHT:
            self.table.selection_set(str(self.matches[0].id))
        self._select()
        scope=('Lookup only; export includes all fights.' if self.merge_mode.get()==ALL_FIGHTS else
               'Select a row, then generate the combined workbooks.')
        self._state(f'{len(self.matches)} shared raid zone(s). {scope}',GREEN,lookup='match')

    def _close(self):
        if not self.busy or messagebox.askyesno('Exit Raid Studio','An export is running. Exit and stop it?',parent=self.root):
            self.root.destroy()


def main():
    root=tk.Tk()
    RaidStudio(root)
    root.mainloop()


if __name__=='__main__':
    main()
