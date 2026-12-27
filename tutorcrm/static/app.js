"use strict";
const $ = id => document.getElementById(id);
const money = n => n.toLocaleString("ru-RU") + " ₽";
const pad = n => String(n).padStart(2, "0");
const clock = n => pad(Math.floor(n/60)) + ":" + pad(n%60);
const dayKey = d => [d.getFullYear(), pad(d.getMonth()+1), pad(d.getDate())].join("-");
const label = (d, options) => d.toLocaleDateString("ru-RU", options);
const dateOf = day => new Date(day+"T12:00:00");
function move(d, days) {
  const result = new Date(d);
  result.setDate(result.getDate()+days);
  return result;
}
let view = "today", date = new Date(), data = {students:[], lessons:[]};
let saveAction, version = 0;
function node(tag, text, cls) {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  if (cls) el.className = cls;
  return el;
}
function button(text, action, cls) {
  const b = node("button", text, cls);
  b.type = "button";
  b.onclick = action;
  return b;
}
function pair(a,b,cls) {
  const div = node("div", undefined, cls);
  div.append(node("b",a), node("small",b));
  return div;
}
async function api(path, method="GET", body, paymentKey) {
  const opts = {method};
  if (body) {
    opts.headers = {"Content-Type":"application/json"};
    opts.body = JSON.stringify(body);
  }
  if (paymentKey) opts.headers["Idempotency-Key"] = paymentKey;
  let response, result;
  try {
    response = await fetch("/api/"+path, opts);
    result = await response.json();
  } catch (error) {
    if (paymentKey) throw Error("Нет подтверждения оплаты. Повторите ту же сумму в этой форме.");
    throw error;
  }
  if (!response.ok) throw Error(typeof result.detail === "string" ? result.detail : "Проверьте поля формы");
  return result;
}
async function reload() {
  const request = ++version;
  try {
    const fresh = await api("state");
    if (request !== version) return;
    data = fresh;
    $("notice").textContent = "";
    render();
  } catch {
    $("notice").textContent = "Не удалось обновить данные. Проверьте подключение к приложению.";
  }
}
function choose(d) {date = d;view = "today";render();}
function week() {
  const monday = move(date, -(date.getDay()+6)%7);
  $("month").textContent = label(date, {month:"long", year:"numeric"});
  $("week").replaceChildren();
  for(let i=0;i<7;i++) {
    const d = move(monday, i);
    const count = data.lessons.filter(l=>l.day===dayKey(d) && l.status!=="cancelled").length;
    const b = button("", ()=>choose(d));
    b.append(node("span",label(d,{weekday:"short"}).toUpperCase()), node("strong",d.getDate()),
             node("span",count ? count+" ур." : "—"));
    b.setAttribute("aria-pressed",dayKey(d)===dayKey(date));
    $("week").append(b);
  }
}
function person(s) {
  const div=node("div",undefined,"who");
  div.append(node("span",s.name[0],"avatar"),pair(s.name,s.subject));
  return div;
}
function lessonRow(l) {
  const row=node("div",undefined,"item");
  const when=pair(clock(l.start)+" – "+clock(l.start+l.duration),
    view==="due" ? label(dateOf(l.day),{day:"numeric",month:"short",year:"numeric"}) : l.duration+" мин","when");
  const status=l.due ? "debt" : l.status;
  const badge={debt:"К оплате",done:"Оплачено",planned:"В планах",cancelled:"Отменено"}[status];
  const amount=pair(l.status==="cancelled" ? "—" : money(l.due || l.fee),
    l.due ? "внесено "+money(l.paid) : "за урок","amount");
  const actions=node("div",undefined,"controls");
  if(l.status==="planned") {
    actions.append(button("Проведено",()=>finish(l,"done")),button("Отменить",()=>finish(l,"cancelled")));
  } else if(l.due) actions.append(button("Внести оплату",()=>payment(l),"primary"));
  row.append(when,person(l),node("span",badge,"tag "+status),amount,actions);
  return row;
}
function studentRow(s) {
  const row=node("div",undefined,"item");
  const due=data.lessons.filter(l=>l.student_id===s.id).reduce((sum,l)=>sum+l.due,0);
  const actions=node("div",undefined,"controls");
  actions.append(button("Назначить урок",()=>lesson(s.id)));
  row.append(person(s),node("span",due ? "Осталось "+money(due) : "Нет долга","tag "+(due?"debt":"done")),
    pair(money(s.fee),"за занятие","amount"),actions);
  return row;
}
function render() {
  const daily=view==="today";
  $("dates").hidden=!daily;
  $("title").textContent={today:"Расписание",students:"Ученики",due:"К оплате"}[view];
  $("mode").textContent=data.demo ? "Деморежим" : "Локальная база";
  document.querySelectorAll("[data-tab]").forEach(b=>b.setAttribute("aria-pressed",b.dataset.tab===view));
  if(daily) week();
  const lessons=daily ? data.lessons.filter(l=>l.day===dayKey(date)) : data.lessons;
  const stats=[
    [daily?"Уроков за день":"Учеников",daily?lessons.filter(l=>l.status!=="cancelled").length:data.students.length],
    [daily?"Оплачено за день":"Всего внесено",money(lessons.reduce((n,l)=>n+l.paid,0))],
    [daily?"Остаток за день":"Всего к оплате",money(lessons.reduce((n,l)=>n+l.due,0))]
  ];
  $("figures").replaceChildren(...stats.map(([title,value])=>{
    const div=node("div",title,"metric");div.append(node("b",value));return div;
  }));
  $("caption").textContent=daily ? label(date,{weekday:"long",day:"numeric",month:"long"}) :
    view==="students" ? "Все ученики" : "Проведённые уроки с долгом";
  const rows=view==="students" ? data.students.map(studentRow) :
    lessons.filter(l=>daily||l.due>0).map(lessonRow);
  const empty={today:"Нет занятий на этот день",students:"Добавьте первого ученика",due:"Все проведённые уроки оплачены"};
  $("list").replaceChildren(...(rows.length ? rows : [node("p",empty[view],"empty")]));
}
function field(text,name,type,value,attrs={}) {
  const label=node("label",text);
  const input=node("input");Object.assign(input,{type,name,required:true,value},attrs);
  label.append(input);return label;
}
const price = (value)=>field("За занятие, ₽","fee","number",value,{min:1,max:1000000});
function form(title,fields,action,submit="Сохранить") {
  $("error").textContent="";
  $("save").textContent=submit;
  $("form-title").textContent=title;
  $("fields").replaceChildren(...fields);
  saveAction=action;
  $("modal").showModal();
}
function student() {
  form("Новый ученик",[field("Имя","name","text","",{maxLength:60}),field("Предмет","subject","text","",{maxLength:60}),price(1000)],
    async f=>{await api("students","POST",{...f,fee:+f.fee});view="students";});
}
function lesson(id) {
  if(!data.students.length) return student();
  const label=node("label","Ученик"), select=node("select");
  select.name="student_id";
  for(const s of data.students) select.add(new Option(s.name+" · "+s.subject,s.id));
  if(id) select.value=id;
  label.append(select);
  const fee=price(1);
  select.onchange=()=>{fee.querySelector("input").value=data.students.find(s=>s.id===+select.value).fee;};
  select.onchange();
  form("Новое занятие",[label,field("Дата","day","date",dayKey(date),{min:"2000-01-01",max:"2100-12-31"}),
    field("Начало","time","time","15:00"),field("Длительность, мин","duration","number",60,{min:15,max:240}),fee],
    async f=>{
      const [h,m]=f.time.split(":").map(Number);
      await api("lessons","POST",{student_id:+f.student_id,day:f.day,start:h*60+m,duration:+f.duration,fee:+f.fee});
      date=dateOf(f.day);view="today";
    });
}
function finish(l,status) {
  const done=status==="done";
  form(done?"Урок проведён?":"Отменить занятие?",
    [node("p",l.name+" · "+clock(l.start)+" · "+money(l.fee)),node("p","После подтверждения статус изменить нельзя.")],
    ()=>api("lessons/"+l.id,"PATCH",{status}),done?"Подтвердить":"Отменить урок");
}
function payment(l) {
  // Retries in this dialog are one intent. Opening a new dialog starts a new payment.
  const key = crypto.randomUUID();
  form("Внести оплату",[node("p",l.name+" · осталось "+money(l.due)),
    field("Получено, ₽","amount","number",l.due,{min:1,max:l.due}),node("p","Проверьте сумму перед записью.")],
    f=>api("lessons/"+l.id+"/payments","POST",{amount:+f.amount},key),"Записать платёж");
}
$("form").onsubmit=async event=>{
  event.preventDefault();
  if($("save").disabled) return;
  $("save").disabled=true;
  try {
    await saveAction(Object.fromEntries(new FormData(event.target)));
    $("modal").close();
    await reload();
  } catch(e) {$("error").textContent=e.message;}
  finally {$("save").disabled=false;}
};
$("close").onclick=$("cancel").onclick=()=>$("modal").close();
$("new-student").onclick=student;
$("new-lesson").onclick=()=>lesson();
$("today").onclick=()=>choose(new Date());
$("next").onclick=()=>choose(move(date,7));
$("prev").onclick=()=>choose(move(date,-7));
$("refresh").onclick=reload;
document.querySelectorAll("[data-tab]").forEach(b=>b.onclick=()=>{view=b.dataset.tab;render();});
reload();
