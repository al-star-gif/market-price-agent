import os
import sqlite3
import datetime
import requests
from bs4 import BeautifulSoup
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
import pandas as pd
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.image import MIMEImage

# Configuration
DB_FILE = "produce_prices.db"
CHART_FILE = "longitudinal_trends.png"
TARGET_MARKETS = ["Jinja", "Mukono", "Bweyogerere", "Nakawa", "Nakasero", "Kalerwe"]
TARGET_COMMODITIES = [
    "Cabbage", "Watermelon", "Matooke", "Maize Grain", 
    "Beans", "Groundnuts", "Robusta Coffee (Kiboko)", 
    "Robusta Coffee (FAQ)", "Eggs (Tray of 30)", "Live Goat"
]

# -------------------------------------------------------------------
# 1. DATABASE SETUP
# -------------------------------------------------------------------
def init_db():
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS daily_prices (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            date TEXT NOT NULL,
            market TEXT NOT NULL,
            commodity TEXT NOT NULL,
            price REAL NOT NULL,
            unit TEXT NOT NULL,
            source TEXT NOT NULL
        )
    ''')
    conn.commit()
    conn.close()

# -------------------------------------------------------------------
# 2. DATA SCRAPING & EXTRACTION
# -------------------------------------------------------------------
def fetch_agric_care_prices(session_cookie=None):
    """
    Extracts prices from agric-care.com/kampala-market.
    Supports authenticated sessions if subscriber credentials are set.
    """
    url = "https://agric-care.com/kampala-market"
    headers = {"User-Agent": "Mozilla/5.0"}
    cookies = {"session": session_cookie} if session_cookie else {}

    records = []
    today_str = datetime.date.today().isoformat()

    try:
        response = requests.get(url, headers=headers, cookies=cookies, timeout=15)
        if response.status_code == 200:
            soup = BeautifulSoup(response.content, "html.parser")
            tables = soup.find_all("table")
            
            for table in tables:
                rows = table.find_all("tr")
                if not rows:
                    continue
                
                # Header extraction
                headers_text = [th.text.strip() for th in rows[0].find_all(["th", "td"])]
                
                for row in rows[1:]:
                    cols = [td.text.strip() for td in row.find_all("td")]
                    if len(cols) < 3:
                        continue
                    
                    commodity_raw = cols[1] if len(cols) > 1 else cols[0]
                    
                    # Map raw scraped columns into structured market records
                    for market in TARGET_MARKETS:
                        if market in headers_text:
                            m_idx = headers_text.index(market)
                            if m_idx < len(cols):
                                price_val = clean_price(cols[m_idx])
                                if price_val > 0:
                                    records.append({
                                        "date": today_str,
                                        "market": market,
                                        "commodity": normalize_commodity_name(commodity_raw),
                                        "price": price_val,
                                        "unit": get_commodity_unit(commodity_raw),
                                        "source": "Agric-Care"
                                    })
    except Exception as e:
        print(f"[Warning] Failed to scrape Agric-Care: {e}")

    return records

def clean_price(val_str):
    """Extract numeric value from UGX currency strings."""
    cleaned = ''.join(c for c in val_str if c.isdigit() or c == '.')
    try:
        return float(cleaned)
    except ValueError:
        return 0.0

def normalize_commodity_name(name):
    name_lower = name.lower()
    if "cabbage" in name_lower: return "Cabbage"
    if "watermelon" in name_lower or "melon" in name_lower: return "Watermelon"
    if "matooke" in name_lower or "banana" in name_lower: return "Matooke"
    if "maize" in name_lower: return "Maize Grain"
    if "bean" in name_lower: return "Beans"
    if "groundnut" in name_lower or "g-nut" in name_lower: return "Groundnuts"
    if "kiboko" in name_lower: return "Robusta Coffee (Kiboko)"
    if "faq" in name_lower: return "Robusta Coffee (FAQ)"
    if "egg" in name_lower: return "Eggs (Tray of 30)"
    if "goat" in name_lower: return "Live Goat"
    return name.title()

def get_commodity_unit(name):
    name_lower = name.lower()
    if any(k in name_lower for k in ["cabbage", "watermelon", "matooke"]):
        return "Unit"
    elif "egg" in name_lower:
        return "Tray (30)"
    elif "goat" in name_lower:
        return "Live Animal"
    return "Kg"

def save_records(records):
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    for r in records:
        cursor.execute('''
            INSERT INTO daily_prices (date, market, commodity, price, unit, source)
            VALUES (?, ?, ?, ?, ?, ?)
        ''', (r["date"], r["market"], r["commodity"], r["price"], r["unit"], r["source"]))
    conn.commit()
    conn.close()

# -------------------------------------------------------------------
# 3. LONGITUDINAL PLOT GENERATION
# -------------------------------------------------------------------
def generate_longitudinal_plot():
    conn = sqlite3.connect(DB_FILE)
    df = pd.read_sql_query("SELECT date, market, commodity, price FROM daily_prices", conn)
    conn.close()

    if df.empty:
        return False

    df['date'] = pd.to_datetime(df['date'])
    commodities = df['commodity'].unique()

    fig, axes = plt.subplots(nrows=len(commodities), ncols=1, figsize=(10, 3 * len(commodities)), sharex=True)
    if len(commodities) == 1:
        axes = [axes]

    for ax, comm in zip(axes, commodities):
        sub_df = df[df['commodity'] == comm]
        for market in sub_df['market'].unique():
            m_df = sub_df[sub_df['market'] == market].sort_values('date')
            ax.plot(m_df['date'], m_df['price'], marker='o', label=market)
        
        ax.set_title(f"Price Trend: {comm} (UGX)", fontsize=11, fontweight='bold')
        ax.set_ylabel("Price (UGX)")
        ax.grid(True, linestyle='--', alpha=0.5)
        ax.legend(loc="upper left", fontsize=8)

    plt.xlabel("Date")
    plt.gca().xaxis.set_major_formatter(mdates.DateFormatter('%b %d'))
    plt.tight_layout()
    plt.savefig(CHART_FILE, dpi=150)
    plt.close()
    return True

# -------------------------------------------------------------------
# 4. HTML EMAIL GENERATION & SENDING
# -------------------------------------------------------------------
def send_email_report(sender_email, sender_password, recipient_email):
    today_str = datetime.date.today().strftime("%d %B %Y")
    
    conn = sqlite3.connect(DB_FILE)
    today_df = pd.read_sql_query(
        "SELECT market, commodity, price, unit FROM daily_prices WHERE date = ?",
        conn, params=(datetime.date.today().isoformat(),)
    )
    conn.close()

    # Build HTML table
    table_html = """
    <table border="1" cellpadding="6" cellspacing="0" style="border-collapse: collapse; font-family: Arial, sans-serif;">
        <tr style="background-color: #2E7D32; color: white;">
            <th>Commodity</th>
            <th>Unit</th>
            <th>Market</th>
            <th>Wholesale Price (UGX)</th>
        </tr>
    """
    
    for _, row in today_df.iterrows():
        table_html += f"""
        <tr>
            <td><b>{row['commodity']}</b></td>
            <td>{row['unit']}</td>
            <td>{row['market']}</td>
            <td>UGX {row['price']:,.0f}</td>
        </tr>
        """
    table_html += "</table>"

    # Assemble MIME Message
    msg = MIMEMultipart('related')
    msg['Subject'] = f"Daily Fresh Produce Wholesale Price Report - {today_str}"
    msg['From'] = sender_email
    msg['To'] = recipient_email

    msg_alternative = MIMEMultipart('alternative')
    msg.attach(msg_alternative)

    html_content = f"""
    <html>
      <body style="font-family: Arial, sans-serif; color: #333;">
        <h2 style="color: #2E7D32;">Fresh Produce Wholesale Price Digest</h2>
        <p>Here is today's wholesale price tracking report for Uganda target markets.</p>
        
        <h3>Today's Summary ({today_str})</h3>
        {table_html}

        <h3>Longitudinal Price Trends</h3>
        <p>Historical price variation since tracking commenced:</p>
        <img src="cid:trend_chart">
        
        <hr>
        <p style="font-size: 11px; color: #777;">Automated Report generated by Fresh Produce Price Agent.</p>
      </body>
    </html>
    """
    msg_alternative.attach(MIMEText(html_content, 'html'))

    # Attach Trend Plot Image
    if os.path.exists(CHART_FILE):
        with open(CHART_FILE, 'rb') as img:
            msg_image = MIMEImage(img.read())
            msg_image.add_header('Content-ID', '<trend_chart>')
            msg_image.add_header('Content-Disposition', 'inline', filename=CHART_FILE)
            msg.attach(msg_image)

    # SMTP Server Transmission
    with smtplib.SMTP_SSL('smtp.gmail.com', 465) as server:
        server.login(sender_email, sender_password)
        server.sendmail(sender_email, recipient_email, msg.as_string())
    print("Email report sent successfully.")

# -------------------------------------------------------------------
# MAIN EXECUTION FLOW
# -------------------------------------------------------------------
if __name__ == "__main__":
    init_db()
    
    # 1. Fetch & Store
    records = fetch_agric_care_prices()
    if records:
        save_records(records)
    
    # 2. Render Plot
    generate_longitudinal_plot()
    
    # 3. Dispatch Email (Set env vars or pass credentials)
    SENDER_EMAIL = os.getenv("SENDER_EMAIL", "your-email@gmail.com")
    SENDER_PASS = os.getenv("SENDER_APP_PASSWORD", "your-app-password")
    RECIPIENT_EMAIL = os.getenv("RECIPIENT_EMAIL", "user@example.com")
    
    send_email_report(SENDER_EMAIL, SENDER_PASS, RECIPIENT_EMAIL)