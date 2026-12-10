"""GreenLoop web application — Flask + server-rendered HTML/CSS (no Streamlit)."""
from datetime import date, datetime
from functools import wraps
import sqlite3
import pandas as pd
from flask import Flask, render_template, request, redirect, url_for, session, flash
import db, services as S
from seed import seed_demo_data, seed_daily_demo_activity, seed_daily_demo_activity

app = Flask(__name__)
app.secret_key = 'replace-this-with-a-long-random-secret-key'
DEMO_CALENDAR_READY = False
DEMO_CALENDAR_READY = False

NAV = [
 ('Dashboard','/'), ('Areas & Pickup Points','/points'), ('Routes','/routes'),
 ('Workers','/workers'), ('Waste Categories','/categories'), ('Collection Schedule','/schedule'),
 ('Collections','/collections'), ('Missed Pickups','/missed'), ('Recycling Partners','/partners'),
 ('Recycling Records','/recycling'), ('Reports','/reports'), ('Excel Import / Export','/excel')]

def connection():
    global DEMO_CALENDAR_READY
    conn = db.get_connection(check_same_thread=False)
    db.init_db(conn)
    if conn.execute('SELECT COUNT(*) FROM users').fetchone()[0] == 0:
        seed_demo_data(conn)
    if not DEMO_CALENDAR_READY and conn.execute('SELECT COUNT(*) FROM areas').fetchone()[0] > 0:
        # Backfill daily demo activity in existing installations as well.
        seed_daily_demo_activity(conn, date(2026, 12, 1), date(2027, 12, 31))
        DEMO_CALENDAR_READY = True
    return conn

def login_required(fn):
    @wraps(fn)
    def wrapped(*a, **kw):
        if 'user' not in session: return redirect(url_for('login'))
        return fn(*a, **kw)
    return wrapped

def frame(title, **context):
    user = session.get('user', {})
    links = NAV if user.get('role') == 'supervisor' else ([("Today's Collections",'/collections')] if user.get('role') == 'worker' else [('Recycling Records','/recycling')])
    return render_template('page.html', title=title, nav=links, user=user, **context)

def records(sql, params=()):
    with connection() as c:
        return S.fetch_df(c, sql, params).fillna('').to_dict('records')

@app.route('/login', methods=['GET','POST'])
def login():
    if request.method == 'POST':
        with connection() as c: user = S.authenticate(c, request.form.get('username',''), request.form.get('password',''))
        if user:
            session['user'] = {k:user[k] for k in ('user_id','username','role','worker_id','partner_id')}
            return redirect(url_for('dashboard'))
        flash('The username or password was not recognized.','error')
    return render_template('login.html')

@app.get('/logout')
def logout(): session.clear(); return redirect(url_for('login'))

@app.get('/')
@login_required
def dashboard():
    if session['user']['role'] == 'worker': return redirect('/collections')
    today = request.args.get('date', date.today().isoformat())
    with connection() as c:
        now = datetime.now().replace(second=0,microsecond=0)
        S.check_escalations(c, now)
        k = S.dashboard_kpis(c, date.fromisoformat(today))
        cases = S.missed_cases_df(c, now)
        trend = S.collected_vs_recycled(c, date.fromisoformat(today), date.fromisoformat(today))
    return frame('Operations overview', kpis=k, cases=cases.to_dict('records'), chart=trend.to_dict('records'), selected_date=today, dashboard=True)

PAGES = {
 'points': ('Areas & Pickup Points', "SELECT p.point_code, p.point_name, a.area_name, p.point_type, p.expected_volume, p.address, p.is_active FROM pickup_points p JOIN areas a ON a.area_id=p.area_id ORDER BY p.point_code"),
 'routes': ('Route Management', "SELECT r.route_code, r.route_name, COUNT(rp.point_id) AS pickup_points, r.is_active FROM routes r LEFT JOIN route_points rp ON rp.route_id=r.route_id GROUP BY r.route_id ORDER BY r.route_code"),
 'workers': ('Worker Management', "SELECT worker_code, name, phone, role, joining_date, is_active FROM workers ORDER BY worker_code"),
 'categories': ('Waste Categories', "SELECT category_name, is_recyclable, description FROM waste_categories ORDER BY category_name"),
 'schedule': ('Collection Schedule', "SELECT r.route_code, w.name AS worker, s.days_of_week, s.start_time, s.end_time, s.valid_from, s.is_active FROM schedules s JOIN routes r ON r.route_id=s.route_id JOIN workers w ON w.worker_id=s.worker_id ORDER BY s.schedule_id DESC"),
 'partners': ('Recycling Partners', "SELECT rp.partner_name, rp.contact_person, rp.phone, rp.address, rp.is_active, GROUP_CONCAT(c.category_name, ', ') AS accepts FROM recycling_partners rp LEFT JOIN partner_categories pc ON pc.partner_id=rp.partner_id LEFT JOIN waste_categories c ON c.category_id=pc.category_id GROUP BY rp.partner_id ORDER BY rp.partner_name"),
 'recycling': ('Recycling Records', "SELECT r.record_date, rp.partner_name, c.category_name, a.area_name, r.weight_kg, r.receipt_no FROM recycling_records r JOIN recycling_partners rp ON rp.partner_id=r.partner_id JOIN waste_categories c ON c.category_id=r.category_id JOIN areas a ON a.area_id=r.area_id ORDER BY r.record_date DESC"),
}

@app.route('/<page>', methods=['GET','POST'])
@login_required
def data_page(page):
    if page not in PAGES: return redirect('/')
    title, sql = PAGES[page]
    if request.method == 'POST':
        f=request.form
        try:
            with connection() as c:
                if page=='points' and f.get('action')=='add_area': S.add_area(c,f['area_name'],f['area_type'],f.get('description',''))
                elif page=='points' and f.get('action')=='add_point': S.add_point(c,f['point_code'],f['point_name'],int(f['area_id']),f.get('address',''),f['point_type'],f['volume'],f.get('contact',''))
                elif page=='workers': S.add_worker(c,f['worker_code'],f['name'],f.get('phone',''),f['role'])
                elif page=='categories': S.add_category(c,f['category_name'],f.get('recyclable')=='on',f.get('description',''))
                elif page=='routes': S.create_route(c,f['route_code'],f['route_name'])
                elif page=='partners':
                    cat_ids=[r['category_id'] for r in S.fetch_df(c,'SELECT category_id FROM waste_categories').to_dict('records')]
                    S.add_partner(c,f['partner_name'],f.get('contact',''),f.get('phone',''),f.get('address',''),cat_ids)
                elif page=='recycling': S.add_recycling_record(c,f['record_date'],int(f['partner_id']),int(f['category_id']),int(f['area_id']),float(f['weight_kg']),f.get('receipt',''),f.get('remarks',''),session['user']['user_id'])
            flash('Your changes have been saved.','success')
        except Exception as e: flash(str(e),'error')
        return redirect('/'+page)
    data=records(sql)
    extra={}
    if page=='points': extra['areas']=records('SELECT area_id,area_name FROM areas ORDER BY area_name')
    if page=='recycling':
        extra['partners']=records('SELECT partner_id,partner_name FROM recycling_partners WHERE is_active=1')
        extra['categories']=records('SELECT category_id,category_name FROM waste_categories')
        extra['areas']=records('SELECT area_id,area_name FROM areas')
    return frame(title, columns=list(data[0].keys()) if data else [], rows=data, page=page, **extra)

@app.route('/collections', methods=['GET','POST'])
@login_required
def collections():
    day=request.values.get('date',date.today().isoformat()); user=session['user']
    with connection() as c:
        tasks=S.get_tasks(c,date.fromisoformat(day),user['worker_id'] if user['role']=='worker' else None)
        categories=S.fetch_df(c,'SELECT category_id,category_name FROM waste_categories ORDER BY category_name').to_dict('records')
        if request.method=='POST':
            try:
                task_id=int(request.form['task_id']); outcome=request.form['outcome']; now=datetime.now()
                if outcome=='Missed': S.report_missed(c,task_id,request.form.get('reason','Other'),user['username'],detected_at=now)
                else:
                    weights={int(x['category_id']):float(request.form.get('weight_'+str(x['category_id']),0)) for x in categories}
                    task=tasks[tasks.task_id==task_id].iloc[0]
                    S.save_collection_log(c,task_id,int(task.worker_id),outcome,weights,request.form.get('actual_time',now.strftime('%Y-%m-%d %H:%M')),request.form.get('remarks',''),user['user_id'],now)
                flash('Collection update saved.','success')
            except Exception as e: flash(str(e),'error')
            return redirect('/collections?date='+day)
    return frame('Collection activity', page='collections', rows=tasks.fillna('').to_dict('records'), categories=categories, selected_date=day)

@app.get('/missed')
@login_required
def missed():
    with connection() as c: rows=S.missed_cases_df(c,datetime.now(),only_open=False)
    return frame('Missed pickups & escalation',columns=list(rows.columns),rows=rows.fillna('').to_dict('records'),page='missed')

@app.get('/reports')
@login_required
def reports():
    start=request.args.get('from','2026-12-01'); end=request.args.get('to',date.today().isoformat()); kind=request.args.get('kind','Collected vs recycled by area')
    with connection() as c:
        if kind=='Missed pickups': df=S.missed_cases_df(c,datetime.now(),only_open=False)
        elif kind=='Area-wise collection by category': df=S.area_collection_report(c,start,end)
        elif kind=='Completion by area': df=S.completion_report(c,start,end,'area')
        elif kind=='Completion by route': df=S.completion_report(c,start,end,'route')
        elif kind=='Completion by worker': df=S.completion_report(c,start,end,'worker')
        elif kind=='Recycling by partner': df=S.recycling_by_partner(c,start,end)
        else: df=S.collected_vs_recycled(c,start,end)
    return frame('Reports & analytics',page='reports',columns=list(df.columns),rows=df.fillna('').to_dict('records'),selected_kind=kind,start=start,end=end)

@app.get('/excel')
@login_required
def excel(): return frame('Excel import & export',page='excel',rows=[])

if __name__=='__main__': app.run(debug=True)
