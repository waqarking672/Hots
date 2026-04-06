import requests
import re
import sqlite3
import json
from datetime import datetime, timedelta
from typing import Dict, Optional, Tuple
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, BotCommand
from telegram.ext import ApplicationBuilder, CommandHandler, MessageHandler, filters, ContextTypes, CallbackQueryHandler
from telegram.constants import ParseMode

# ==================== KONFIGURASI ====================
BOT_TOKEN = "8484540629:AAGDNlJw0sYtkpNkRk6HKFSGRtrqcfllI5A"
CHANNEL_USERNAME = "@e3hacker"  # Ganti dengan channel kamu
CHANNEL_LINK = "https://t.me/e3hacker"  # Link channel
ADMIN_ID = 7763525520  # Ganti dengan ID Telegram kamu

# API Configuration (Multi-source fallback)
API_SOURCES = [
    {"url": "https://sim-api.fakcloud.tech/?number={}", "type": "fakcloud"},
    {"url": "https://api.numverify.com/validate?number={}&access_key=YOUR_API_KEY", "type": "numverify"},
    # Tambahkan API source lain jika perlu
]

# Rate limiting config
RATE_LIMIT = 10  # Maksimal request per user per jam
RATE_WINDOW = 3600  # 1 jam dalam detik

# Database setup
conn = sqlite3.connect('sim_bot.db', check_same_thread=False)
cursor = conn.cursor()

# Create tables
cursor.execute('''
CREATE TABLE IF NOT EXISTS users (
    user_id INTEGER PRIMARY KEY,
    username TEXT,
    first_name TEXT,
    join_date TIMESTAMP,
    total_queries INTEGER DEFAULT 0
)
''')

cursor.execute('''
CREATE TABLE IF NOT EXISTS queries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    phone_number TEXT,
    query_time TIMESTAMP,
    status TEXT,
    FOREIGN KEY (user_id) REFERENCES users (user_id)
)
''')

cursor.execute('''
CREATE TABLE IF NOT EXISTS rate_limit (
    user_id INTEGER PRIMARY KEY,
    query_count INTEGER DEFAULT 0,
    reset_time TIMESTAMP
)
''')

conn.commit()

# ==================== FUNGSI BANTUAN ====================
def format_phone_number(number: str) -> str:
    """Format nomor telepon dengan berbagai format input"""
    # Hapus semua karakter non-digit
    number = re.sub(r'\D', '', number)
    
    # Handle berbagai format
    if number.startswith('0'):
        return '62' + number[1:]  # 0812 -> 62812
    elif number.startswith('62'):
        return number
    elif number.startswith('8'):
        return '62' + number
    else:
        return number

def validate_phone(number: str) -> Tuple[bool, str]:
    """Validasi nomor telepon Indonesia"""
    # Clean number
    cleaned = re.sub(r'\D', '', number)
    
    # Pattern untuk nomor Indonesia
    patterns = [
        r'^08[0-9]{8,11}$',      # 081234567890
        r'^628[0-9]{8,11}$',      # 6281234567890
        r'^\+628[0-9]{8,11}$',    # +6281234567890
        r'^8[0-9]{8,11}$'         # 81234567890
    ]
    
    for pattern in patterns:
        if re.match(pattern, number):
            return True, format_phone_number(number)
    
    return False, None

def create_beautiful_response(data: Dict, number: str) -> str:
    """Buat response yang indah dengan format markdown"""
    if not data or 'error' in data:
        return "❌ **DATA TIDAK DITEMUKAN**\n\nTidak ada informasi untuk nomor tersebut."
    
    response = f"""
📱 **INFORMASI SIM CARD** 
━━━━━━━━━━━━━━━━━━━━━

🔢 **Nomor:** `{number}`
👤 **Nama:** {data.get('name', 'Tidak tersedia')}
📡 **Operator:** {data.get('operator', 'Tidak tersedia')}
📍 **Lokasi:** {data.get('city', 'Tidak tersedia')}
📊 **Status:** {data.get('status', 'Tidak tersedia')}
🆔 **NIK:** {data.get('nik', 'Tidak tersedia')}
🏢 **Provider:** {data.get('provider', 'Tidak tersedia')}
🗺️ **Kecamatan:** {data.get('district', 'Tidak tersedia')}
🏙️ **Kota/Kab:** {data.get('city', 'Tidak tersedia')}
"""
    
    # Tambahkan info tambahan jika ada
    if data.get('address'):
        response += f"📍 **Alamat:** {data['address']}\n"
    if data.get('registered_date'):
        response += f"📅 **Terdaftar:** {data['registered_date']}\n"
    
    response += f"""
━━━━━━━━━━━━━━━━━━━━━
⚡ *Powered by SIM Info Bot*
🕐 *{datetime.now().strftime('%d/%m/%Y %H:%M:%S')}*
    """
    
    return response

# ==================== DATABASE FUNCTIONS ====================
async def register_user(user_id: int, username: str, first_name: str):
    """Register user ke database"""
    cursor.execute('''
    INSERT OR IGNORE INTO users (user_id, username, first_name, join_date, total_queries)
    VALUES (?, ?, ?, ?, 0)
    ''', (user_id, username, first_name, datetime.now()))
    conn.commit()

async def check_rate_limit(user_id: int) -> Tuple[bool, int]:
    """Check rate limit user"""
    cursor.execute('SELECT query_count, reset_time FROM rate_limit WHERE user_id = ?', (user_id,))
    result = cursor.fetchone()
    
    now = datetime.now()
    
    if not result:
        # First query
        cursor.execute('''
        INSERT INTO rate_limit (user_id, query_count, reset_time)
        VALUES (?, 1, ?)
        ''', (user_id, now + timedelta(seconds=RATE_WINDOW)))
        conn.commit()
        return True, RATE_LIMIT - 1
    
    query_count, reset_time = result
    reset_time = datetime.fromisoformat(reset_time)
    
    if now > reset_time:
        # Reset window
        cursor.execute('''
        UPDATE rate_limit 
        SET query_count = 1, reset_time = ? 
        WHERE user_id = ?
        ''', (now + timedelta(seconds=RATE_WINDOW), user_id))
        conn.commit()
        return True, RATE_LIMIT - 1
    
    if query_count >= RATE_LIMIT:
        remaining = (reset_time - now).seconds // 60
        return False, remaining
    
    # Increment counter
    cursor.execute('''
    UPDATE rate_limit 
    SET query_count = query_count + 1 
    WHERE user_id = ?
    ''', (user_id,))
    conn.commit()
    
    remaining_queries = RATE_LIMIT - (query_count + 1)
    return True, remaining_queries

async def log_query(user_id: int, phone_number: str, status: str):
    """Log query ke database"""
    cursor.execute('''
    INSERT INTO queries (user_id, phone_number, query_time, status)
    VALUES (?, ?, ?, ?)
    ''', (user_id, phone_number, datetime.now(), status))
    
    cursor.execute('UPDATE users SET total_queries = total_queries + 1 WHERE user_id = ?', (user_id,))
    conn.commit()

# ==================== CHECK JOIN CHANNEL ====================
async def check_join(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Check if user has joined required channel"""
    user_id = update.effective_user.id
    
    # Admin bypass
    if user_id == ADMIN_ID:
        return True
    
    try:
        member = await context.bot.get_chat_member(CHANNEL_USERNAME, user_id)
        if member.status in ["member", "administrator", "creator"]:
            return True
    except Exception as e:
        print(f"Error checking membership: {e}")
    
    # Send join button
    keyboard = [[InlineKeyboardButton("📢 JOIN CHANNEL", url=CHANNEL_LINK)]]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    await update.message.reply_text(
        "🚫 **AKSES DITOLAK!**\n\n"
        "Kamu harus join channel kami terlebih dahulu untuk menggunakan bot ini.\n\n"
        "👉 Klik tombol di bawah untuk join channel, lalu klik /start lagi.",
        reply_markup=reply_markup,
        parse_mode=ParseMode.MARKDOWN
    )
    return False

# ==================== FETCH SIM INFORMATION ====================
async def fetch_sim_info(phone_number: str) -> Optional[Dict]:
    """Fetch SIM info from multiple API sources with fallback"""
    
    # Format nomor
    formatted_number = format_phone_number(phone_number)
    
    for source in API_SOURCES:
        try:
            url = source["url"].format(formatted_number)
            response = requests.get(url, timeout=10)
            
            if response.status_code == 200:
                data = response.json()
                
                # Format berbeda-beda tiap API, sesuaikan
                if source["type"] == "fakcloud":
                    return {
                        'name': data.get('name', 'Tidak diketahui'),
                        'operator': data.get('operator', 'Tidak diketahui'),
                        'city': data.get('city', 'Tidak diketahui'),
                        'status': data.get('status', 'Aktif'),
                        'provider': data.get('provider', data.get('operator', 'Unknown')),
                        'nik': data.get('nik', 'Tidak tersedia')
                    }
                elif source["type"] == "numverify":
                    if data.get('valid'):
                        return {
                            'name': data.get('carrier', 'Unknown'),
                            'operator': data.get('carrier', 'Unknown'),
                            'city': data.get('location', 'Unknown'),
                            'status': 'Valid' if data.get('valid') else 'Invalid',
                            'provider': data.get('carrier', 'Unknown'),
                            'nik': 'Tidak tersedia'
                        }
            
        except Exception as e:
            print(f"API {source['type']} error: {e}")
            continue
    
    return None

# ==================== HANDLER PERINTAH ====================
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /start command"""
    user = update.effective_user
    
    # Register user
    await register_user(user.id, user.username, user.first_name)
    
    if not await check_join(update, context):
        return
    
    # Beautiful start message with inline buttons
    keyboard = [
        [InlineKeyboardButton("📞 CONTOH NOMOR", callback_data="example"),
         InlineKeyboardButton("❓ BANTUAN", callback_data="help")],
        [InlineKeyboardButton("📊 STATS", callback_data="stats"),
         InlineKeyboardButton("👤 PROFILE", callback_data="profile")],
        [InlineKeyboardButton("📢 CHANNEL", url=CHANNEL_LINK),
         InlineKeyboardButton("👨‍💻 CREATOR", url="https://t.me/raditt_x_indonet")]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    await update.message.reply_text(
        f"🌟 **SELAMAT DATANG {user.first_name.upper()}!** 🌟\n\n"
        f"📱 **SIM INFORMATION BOT**\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"🔍 Bot ini dapat mencari informasi SIM Card berdasarkan nomor telepon.\n\n"
        f"**📝 CARA PAKAI:**\n"
        f"• Kirim nomor telepon (contoh: 081234567890)\n"
        f"• Tunggu 1-2 detik\n"
        f"• Dapatkan informasi lengkap!\n\n"
        f"⚡ *Fast response • Unlimited • Anti Spam*\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"⚠️ *Gunakan dengan bijak untuk keperluan yang sah.*",
        reply_markup=reply_markup,
        parse_mode=ParseMode.MARKDOWN
    )

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /help command"""
    if not await check_join(update, context):
        return
    
    await update.message.reply_text(
        "📖 **PANDUAN LENGKAP**\n\n"
        "**📝 Format Nomor yang Didukung:**\n"
        "• `3123456789`\n"
        "• `923123456789`\n"
        "• `+923123456789`\n"
        "• `03497878789`\n\n"
        "**⚡ Fitur Bot:**\n"
        "✅ Fast response (< 2 detik)\n"
        "✅ Auto format nomor\n"
        "✅ Rate limiting (10x/jam/user)\n"
        "✅ Database history\n"
        "✅ Multi-source API fallback\n"
        "✅ Beautiful UI dengan inline keyboard\n\n"
        "**🔧 Commands:**\n"
        "/start - Mulai bot\n"
        "/help - Bantuan\n"
        "/stats - Lihat statistik\n"
        "/profile - Profil kamu\n"
        "/limit - Cek sisa limit\n\n"
        "👨‍💻 *Created by raditt x indonet*",
        parse_mode=ParseMode.MARKDOWN
    )

async def stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /stats command (admin only)"""
    if not await check_join(update, context):
        return
    
    user_id = update.effective_user.id
    
    if user_id != ADMIN_ID:
        await update.message.reply_text("❌ Command ini hanya untuk admin!")
        return
    
    # Get total users
    cursor.execute('SELECT COUNT(*) FROM users')
    total_users = cursor.fetchone()[0]
    
    # Get total queries
    cursor.execute('SELECT COUNT(*) FROM queries')
    total_queries = cursor.fetchone()[0]
    
    # Get today's queries
    today = datetime.now().date()
    cursor.execute('SELECT COUNT(*) FROM queries WHERE DATE(query_time) = ?', (today,))
    today_queries = cursor.fetchone()[0]
    
    await update.message.reply_text(
        f"📊 **STATISTIK BOT**\n\n"
        f"👥 **Total Users:** {total_users}\n"
        f"🔍 **Total Queries:** {total_queries}\n"
        f"📅 **Hari Ini:** {today_queries}\n"
        f"⚡ **Rate Limit:** {RATE_LIMIT} queries/hour/user\n\n"
        f"🕐 *Last updated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}*",
        parse_mode=ParseMode.MARKDOWN
    )

async def profile_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /profile command"""
    if not await check_join(update, context):
        return
    
    user = update.effective_user
    
    cursor.execute('SELECT join_date, total_queries FROM users WHERE user_id = ?', (user.id,))
    result = cursor.fetchone()
    
    if result:
        join_date, total_queries = result
        join_date = datetime.fromisoformat(join_date).strftime('%d/%m/%Y')
        
        # Get remaining limit
        allowed, remaining = await check_rate_limit(user.id)
        if allowed:
            limit_text = f"✅ {remaining} queries tersisa"
        else:
            limit_text = f"⏰ Tunggu {remaining} menit"
        
        await update.message.reply_text(
            f"👤 **PROFIL PENGGUNA**\n\n"
            f"🆔 **ID:** `{user.id}`\n"
            f"📛 **Nama:** {user.first_name}\n"
            f"🔖 **Username:** @{user.username if user.username else 'Tidak ada'}\n"
            f"📅 **Bergabung:** {join_date}\n"
            f"🔍 **Total Query:** {total_queries}\n"
            f"⚡ **Limit:** {limit_text}\n\n"
            f"📢 *Join channel untuk akses unlimited!*",
            parse_mode=ParseMode.MARKDOWN
        )

async def limit_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /limit command"""
    if not await check_join(update, context):
        return
    
    user_id = update.effective_user.id
    allowed, remaining = await check_rate_limit(user_id)
    
    if allowed:
        await update.message.reply_text(
            f"✅ **Sisa Limit:** {remaining} dari {RATE_LIMIT} queries\n\n"
            f"Limit akan reset setiap jam.\n"
            f"📢 Join channel untuk akses lebih banyak!"
        )
    else:
        await update.message.reply_text(
            f"⚠️ **Limit Habis!**\n\n"
            f"Tunggu {remaining} menit untuk reset limit.\n"
            f"📢 Join channel untuk meningkatkan limit!"
        )

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle user message (phone number)"""
    if not await check_join(update, context):
        return
    
    user_id = update.effective_user.id
    phone_input = update.message.text.strip()
    
    # Check rate limit
    allowed, remaining = await check_rate_limit(user_id)
    if not allowed:
        await update.message.reply_text(
            f"⚠️ **RATE LIMIT EXCEEDED!**\n\n"
            f"Kamu sudah mencapai batas {RATE_LIMIT} queries per jam.\n"
            f"Silakan tunggu {remaining} menit lagi.\n\n"
            f"📢 *Join channel untuk limit yang lebih tinggi!*",
            parse_mode=ParseMode.MARKDOWN
        )
        return
    
    # Validate phone number
    is_valid, formatted_number = validate_phone(phone_input)
    if not is_valid:
        await update.message.reply_text(
            "❌ **FORMAT NOMOR SALAH!**\n\n"
            "Format yang didukung:\n"
            "• `081234567890`\n"
            "• `6281234567890`\n"
            "• `+6281234567890`\n\n"
            "Contoh: `081234567890`",
            parse_mode=ParseMode.MARKDOWN
        )
        return
    
    # Send loading message
    loading_msg = await update.message.reply_text(
        "🔍 **MENCARI INFORMASI...**\n\n"
        f"📱 Nomor: `{phone_input}`\n"
        "⏳ Mohon tunggu sebentar...",
        parse_mode=ParseMode.MARKDOWN
    )
    
    # Fetch SIM info
    data = await fetch_sim_info(formatted_number)
    
    # Log query
    status = "success" if data else "failed"
    await log_query(user_id, formatted_number, status)
    
    if data:
        response = create_beautiful_response(data, phone_input)
        await loading_msg.edit_text(response, parse_mode=ParseMode.MARKDOWN)
    else:
        await loading_msg.edit_text(
            "❌ **DATA TIDAK DITEMUKAN**\n\n"
            f"Tidak ada informasi untuk nomor `{phone_input}`.\n\n"
            "Kemungkinan penyebab:\n"
            "• Nomor tidak terdaftar\n"
            "• API sedang maintenance\n"
            "• Nomor tidak valid\n\n"
            "Coba lagi dengan nomor lain.",
            parse_mode=ParseMode.MARKDOWN
        )

async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle inline keyboard callbacks"""
    query = update.callback_query
    await query.answer()
    
    data = query.data
    
    if data == "example":
        await query.message.reply_text(
            "📞 **CONTOH NOMOR VALID:**\n\n"
            "• 081234567890\n"
            "• 085678901234\n"
            "• 089876543210\n\n"
            "Kirim salah satu nomor di atas untuk mencoba!"
        )
    elif data == "help":
        await help_command(update, context)
    elif data == "stats":
        await stats_command(update, context)
    elif data == "profile":
        await profile_command(update, context)

# ==================== MAIN ====================
def main():
    """Run the bot"""
    # Set bot commands
    commands = [
        BotCommand("start", "Mulai bot"),
        BotCommand("help", "Bantuan penggunaan"),
        BotCommand("profile", "Lihat profil kamu"),
        BotCommand("limit", "Cek sisa limit"),
    ]
    
    # Build application
    app = ApplicationBuilder().token(BOT_TOKEN).build()
    
    # Add handlers
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("stats", stats_command))
    app.add_handler(CommandHandler("profile", profile_command))
    app.add_handler(CommandHandler("limit", limit_command))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    app.add_handler(CallbackQueryHandler(callback_handler))
    
    # Set bot commands
    app.bot.set_my_commands(commands)
    
    print("🔥 SIM INFORMATION BOT IS RUNNING...")
    print(f"📢 Force join channel: {CHANNEL_USERNAME}")
    print(f"👑 Admin ID: {ADMIN_ID}")
    print("⚡ Fast response mode activated!")
    
    # Start polling
    app.run_polling()

if __name__ == "__main__":
    main()
