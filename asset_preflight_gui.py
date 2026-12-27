"""Optional local desktop interface, requires Python with Tkinter."""
from __future__ import annotations
import threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from pathlib import Path
import json
import queue
import asset_preflight as ap

class App:
    def __init__(self,root):
        self.root=root;self.reports=[];self.jobs=queue.Queue();self.running=False
        root.title("Game Asset Preflight");root.geometry("1040x670");root.minsize(720,440)
        root.columnconfigure(0,weight=1);root.rowconfigure(3,weight=1)
        style=ttk.Style(root)
        try:style.theme_use("clam")
        except tk.TclError:pass
        style.configure("Heading.TLabel",font=("Segoe UI",22,"bold"),foreground="#203746")
        style.configure("Stat.TLabel",font=("Segoe UI",12,"bold"))
        style.configure("Treeview",rowheight=27)
        header=ttk.Frame(root,padding=(18,15,18,8));header.grid(sticky="ew")
        ttk.Label(header,text="Game Asset Preflight",style="Heading.TLabel").pack(anchor="w")
        ttk.Label(header,text="GLB / glTF · Nur lesende Prüfung · Keine Datenübertragung").pack(anchor="w")
        controls=ttk.Frame(root,padding=(18,6));controls.grid(sticky="ew");controls.columnconfigure(0,weight=1)
        self.path=tk.StringVar()
        self.entry=ttk.Entry(controls,textvariable=self.path);self.entry.grid(row=0,column=0,sticky="ew",padx=(0,8))
        self.filebtn=ttk.Button(controls,text="Modell öffnen",command=self.choose_file);self.filebtn.grid(row=0,column=1,padx=3)
        self.dirbtn=ttk.Button(controls,text="Ordner öffnen",command=self.choose_dir);self.dirbtn.grid(row=0,column=2,padx=3)
        self.scanbtn=ttk.Button(controls,text="Prüfen",command=self.start);self.scanbtn.grid(row=0,column=3,padx=3)
        self.stats=tk.StringVar(value="Noch kein Scan")
        self.status=tk.StringVar(value="Modell oder Projektordner auswählen.")
        info=ttk.Frame(root,padding=(18,5));info.grid(sticky="ew");info.columnconfigure(1,weight=1)
        ttk.Label(info,textvariable=self.stats,style="Stat.TLabel").grid(row=0,column=0,sticky="w")
        self.htmlbtn=ttk.Button(info,text="HTML-Bericht",command=lambda:self.export("html"),state="disabled");self.htmlbtn.grid(row=0,column=2,padx=4)
        self.jsonbtn=ttk.Button(info,text="JSON-Bericht",command=lambda:self.export("json"),state="disabled");self.jsonbtn.grid(row=0,column=3,padx=4)
        pane=ttk.Frame(root,padding=(18,8));pane.grid(row=3,sticky="nsew");pane.columnconfigure(0,weight=1);pane.rowconfigure(0,weight=1)
        columns=("asset","level","code","location")
        self.tree=ttk.Treeview(pane,columns=columns,show="headings",selectmode="browse")
        for c,title,width in zip(columns,("Datei","Stufe","Code","Pfad"),(215,75,240,240)):
            self.tree.heading(c,text=title);self.tree.column(c,width=width,minwidth=60,stretch=True)
        self.tree.tag_configure("error",foreground="#a22c33")
        self.tree.tag_configure("warning",foreground="#936700")
        self.tree.grid(row=0,column=0,sticky="nsew")
        sb=ttk.Scrollbar(pane,orient="vertical",command=self.tree.yview);sb.grid(row=0,column=1,sticky="ns");self.tree.configure(yscrollcommand=sb.set)
        self.details=tk.Text(pane,height=4,wrap="word",background="#f4f7f8",relief="flat",padx=8,pady=8,state="disabled")
        self.details.grid(row=1,column=0,columnspan=2,sticky="ew",pady=(8,0))
        self.tree.bind("<<TreeviewSelect>>",self.show_details);self.messages={}
        footer=ttk.Frame(root,padding=(18,4,18,12));footer.grid(sticky="ew")
        ttk.Label(footer,textvariable=self.status).pack(anchor="w")
        ttk.Label(footer,text="Begrenzte Vorprüfung; zusätzlich Khronos-Validator und echten Import im Zielsystem verwenden.",foreground="#52606d").pack(anchor="w")
        root.after(100,self.poll)

    def choose_file(self):
        val=filedialog.askopenfilename(filetypes=[("glTF / GLB","*.gltf *.glb"),("Alle Dateien","*.*")])
        if val:self.path.set(val);self.start()
    def choose_dir(self):
        val=filedialog.askdirectory()
        if val:self.path.set(val);self.start()
    def start(self):
        if self.running:return
        p=self.path.get().strip()
        if not p:messagebox.showinfo("Pfad auswählen","Bitte ein Modell oder einen Ordner auswählen.");return
        self.running=True
        for b in (self.filebtn,self.dirbtn,self.scanbtn,self.htmlbtn,self.jsonbtn):b.configure(state="disabled")
        self.status.set("Lokal wird geprüft …")
        def work():
            try:self.jobs.put(("ok",ap.scan(Path(p))))
            except Exception as exc:self.jobs.put(("error",str(exc)))
        threading.Thread(target=work,daemon=True).start()
    def poll(self):
        try:
            kind,value=self.jobs.get_nowait();self.running=False
            for b in (self.filebtn,self.dirbtn,self.scanbtn):b.configure(state="normal")
            if kind=="ok":self.render(value)
            else:
                self.status.set("Prüfung fehlgeschlagen: "+value)
                if self.reports:
                    self.htmlbtn.configure(state="normal");self.jsonbtn.configure(state="normal")
        except queue.Empty:pass
        self.root.after(100,self.poll)
    def render(self,reports):
        self.reports=reports;self.messages.clear()
        for row in self.tree.get_children():self.tree.delete(row)
        s=ap.summary(reports)["summary"]
        self.stats.set(f"{s['assets']} Modelle  ·  {s['errors']} Fehler  ·  {s['warnings']} Warnungen")
        self.status.set("Prüfung abgeschlossen. Detail anklicken oder Bericht speichern." if reports else "Keine GLB/glTF-Dateien gefunden.")
        for r in reports:
            if not r.findings:
                item=self.tree.insert("","end",values=(r.asset,"OK","Keine abgedeckten Probleme","/"))
                self.messages[item]="Diese begrenzte Vorprüfung meldet keine Fehler. Ein vollständiger Validator und Engine-Import bleiben erforderlich."
            for f in r.findings:
                item=self.tree.insert("","end",values=(r.asset,f.severity,f.code,f.location),tags=(f.severity,))
                self.messages[item]=f.message
            if r.omitted_findings:
                item=self.tree.insert("","end",values=(r.asset,"Info","Weitere Meldungen","/"))
                self.messages[item]=f"{r.omitted_findings} weitere Meldungen wurden nicht einzeln dargestellt."
        for b in (self.htmlbtn,self.jsonbtn):b.configure(state="normal" if reports else "disabled")
    def show_details(self,event=None):
        rows=self.tree.selection();text=self.messages.get(rows[0],"") if rows else ""
        self.details.configure(state="normal");self.details.delete("1.0","end");self.details.insert("1.0",text);self.details.configure(state="disabled")
    def export(self,kind):
        if not self.reports:return
        val=filedialog.asksaveasfilename(defaultextension="."+kind,filetypes=[(kind.upper(),"*."+kind)])
        if not val:return
        try:
            p=Path(val)
            # Never write an arbitrary or existing source path.
            if p.suffix.lower()!="."+kind:raise ValueError("Bitte die passende Berichtsdateiendung verwenden.")
            with p.open("x",encoding="utf-8") as f:
                if kind=="html":f.write(ap.html_report(self.reports))
                else:json.dump(ap.summary(self.reports),f,indent=2,ensure_ascii=False)
            self.status.set("Bericht gespeichert: "+p.name)
        except (OSError,ValueError) as exc:messagebox.showerror("Speichern fehlgeschlagen",str(exc))

if __name__=="__main__":
    try:
        root=tk.Tk();App(root);root.mainloop()
    except tk.TclError as exc:
        print("Desktop-Oberfläche nicht verfügbar:",exc)
        print("Alternativ: python asset_preflight.py --help")
        raise SystemExit(2)
