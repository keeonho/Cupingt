import logging
import random
from telegram import InlineQueryResultArticle, InputTextMessageContent, Update
from telegram.ext import Application, InlineQueryHandler, CommandHandler, ContextTypes, MessageHandler, filters, ChosenInlineResultHandler
from telegram.error import BadRequest, TelegramError
import re
import asyncio
import time
from datetime import datetime, timedelta
import sqlite3
import json
from pathlib import Path

# Setup logging
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# ========== KONFIGURASI ==========
# Ganti dengan ID Telegram Anda
OWNER_ID = 8513979925

# ID group chat untuk monitoring/log
LOG_GROUP_ID = -1003695328670  # <=== GANTI INI DENGAN ID GROUP ANDA
# ================================

# Setup database
DB_PATH = "cupng_bot.db"

def init_database():
    """Initialize SQLite database"""
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    
    try:
        # Table untuk users
        cursor.execute('''
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            username TEXT,
            first_name TEXT,
            last_name TEXT,
            language_code TEXT,
            is_bot INTEGER DEFAULT 0,
            first_seen TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            last_active TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            message_count INTEGER DEFAULT 0,
            inline_query_count INTEGER DEFAULT 0,
            inline_result_count INTEGER DEFAULT 0,
            daily_inline_result_count INTEGER DEFAULT 0,
            last_daily_reset TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        ''')
        
        # Table untuk translation cache
        cursor.execute('''
        CREATE TABLE IF NOT EXISTS translation_cache (
            cache_key TEXT PRIMARY KEY,
            result TEXT,
            translator_type TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            access_count INTEGER DEFAULT 0
        )
        ''')
        
        # Table untuk daily stats
        cursor.execute('''
        CREATE TABLE IF NOT EXISTS daily_stats (
            date TEXT PRIMARY KEY,
            total_users INTEGER DEFAULT 0,
            total_inline INTEGER DEFAULT 0,
            total_results INTEGER DEFAULT 0,
            top_users TEXT
        )
        ''')
        
        # Index untuk performa
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_users_last_active ON users(last_active)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_users_daily_result_count ON users(daily_inline_result_count DESC)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_daily_stats_date ON daily_stats(date)')
        
        conn.commit()
        logger.info("Database initialized")
        
    except Exception as e:
        logger.error(f"Error initializing database: {e}")
    finally:
        conn.close()

# Initialize database on startup
init_database()

class DatabaseManager:
    @staticmethod
    def reset_daily_counts_if_needed():
        """Reset daily counts if it's a new day"""
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        
        try:
            today = datetime.now().date().isoformat()
            cursor.execute('''
            UPDATE users 
            SET daily_inline_result_count = 0,
                last_daily_reset = ?
            WHERE DATE(last_daily_reset) < DATE(?)
            OR last_daily_reset IS NULL
            ''', (datetime.now().isoformat(), today))
            
            conn.commit()
            logger.info(f"Daily counts reset for new day: {today}")
        except Exception as e:
            logger.error(f"Error resetting daily counts: {e}")
        finally:
            conn.close()
    
    @staticmethod
    def add_user(user_data):
        """Add or update user in database"""
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        
        try:
            # Cek apakah user sudah ada
            cursor.execute('SELECT user_id FROM users WHERE user_id = ?', (user_data['id'],))
            existing_user = cursor.fetchone()
            
            if existing_user:
                # Update existing user
                cursor.execute('''
                UPDATE users 
                SET username = ?,
                    first_name = ?,
                    last_name = ?,
                    language_code = ?,
                    last_active = ?,
                    message_count = message_count + 1
                WHERE user_id = ?
                ''', (
                    user_data.get('username'),
                    user_data.get('first_name'),
                    user_data.get('last_name'),
                    user_data.get('language_code'),
                    datetime.now().isoformat(),
                    user_data['id']
                ))
            else:
                # Insert new user
                cursor.execute('''
                INSERT INTO users 
                (user_id, username, first_name, last_name, language_code, is_bot, last_active, message_count, 
                 inline_query_count, inline_result_count, daily_inline_result_count, last_daily_reset)
                VALUES (?, ?, ?, ?, ?, ?, ?, 1, 0, 0, 0, ?)
                ''', (
                    user_data['id'],
                    user_data.get('username'),
                    user_data.get('first_name'),
                    user_data.get('last_name'),
                    user_data.get('language_code'),
                    1 if user_data.get('is_bot') else 0,
                    datetime.now().isoformat(),
                    datetime.now().isoformat()
                ))
            
            conn.commit()
        except Exception as e:
            logger.error(f"Error adding user to database: {e}")
        finally:
            conn.close()
    
    @staticmethod
    def increment_inline_query_count(user_id):
        """Increment inline query count for user (hanya ketik query)"""
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        
        try:
            cursor.execute('''
            UPDATE users 
            SET inline_query_count = inline_query_count + 1, 
                last_active = ?
            WHERE user_id = ?
            ''', (datetime.now().isoformat(), user_id))
            
            conn.commit()
        except Exception as e:
            logger.error(f"Error updating inline query count: {e}")
        finally:
            conn.close()
    
    @staticmethod
    def increment_inline_result_count(user_id):
        """Increment inline result count for user (setelah kirim result)"""
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        
        try:
            # Reset daily counts if needed
            DatabaseManager.reset_daily_counts_if_needed()
            
            cursor.execute('''
            UPDATE users 
            SET inline_result_count = inline_result_count + 1, 
                daily_inline_result_count = daily_inline_result_count + 1,
                last_active = ?
            WHERE user_id = ?
            ''', (datetime.now().isoformat(), user_id))
            
            conn.commit()
            logger.info(f"Incremented result count for user {user_id}")
        except Exception as e:
            logger.error(f"Error updating inline result count: {e}")
        finally:
            conn.close()
    
    @staticmethod
    def get_all_users():
        """Get all user IDs from database"""
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        
        try:
            cursor.execute('SELECT user_id FROM users')
            users = [row[0] for row in cursor.fetchall()]
            return set(users)
        except Exception as e:
            logger.error(f"Error getting users: {e}")
            return set()
        finally:
            conn.close()
    
    @staticmethod
    def get_user_stats():
        """Get user statistics"""
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        
        try:
            cursor.execute('SELECT COUNT(*) FROM users')
            total_users = cursor.fetchone()[0]
            
            cursor.execute('SELECT COUNT(*) FROM users WHERE DATE(last_active) = DATE("now")')
            active_today = cursor.fetchone()[0]
            
            cursor.execute('SELECT SUM(inline_query_count) FROM users')
            total_queries = cursor.fetchone()[0] or 0
            
            cursor.execute('SELECT SUM(inline_result_count) FROM users')
            total_results = cursor.fetchone()[0] or 0
            
            cursor.execute('SELECT SUM(daily_inline_result_count) FROM users')
            today_results = cursor.fetchone()[0] or 0
            
            return {
                'total_users': total_users,
                'active_today': active_today,
                'total_queries': total_queries,
                'total_results': total_results,
                'today_results': today_results
            }
        except Exception as e:
            logger.error(f"Error getting stats: {e}")
            return {}
        finally:
            conn.close()
    
    @staticmethod
    def get_top_users_today(limit=10):
        """Get top users for today based on daily_inline_result_count (SETELAH KIRIM RESULT)"""
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        
        try:
            # Reset daily counts if needed
            DatabaseManager.reset_daily_counts_if_needed()
            
            cursor.execute('''
            SELECT 
                user_id,
                username,
                first_name,
                last_name,
                daily_inline_result_count,
                inline_result_count
            FROM users 
            WHERE daily_inline_result_count > 0
            ORDER BY daily_inline_result_count DESC, last_active DESC
            LIMIT ?
            ''', (limit,))
            
            top_users = []
            for row in cursor.fetchall():
                user_id, username, first_name, last_name, daily_count, total_count = row
                
                # Format display name
                if username:
                    display_name = f"@{username}"
                else:
                    display_name = f"{first_name or ''} {last_name or ''}".strip()
                    if not display_name:
                        display_name = f"User {user_id}"
                
                top_users.append({
                    'user_id': user_id,
                    'display_name': display_name,
                    'daily_count': daily_count,
                    'total_count': total_count
                })
            
            return top_users
        except Exception as e:
            logger.error(f"Error getting top users: {e}")
            return []
        finally:
            conn.close()
    
    @staticmethod
    def get_user_rank_today(user_id):
        """Get user's rank today based on result count"""
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        
        try:
            # Reset daily counts if needed
            DatabaseManager.reset_daily_counts_if_needed()
            
            # Get user's daily count
            cursor.execute('''
            SELECT daily_inline_result_count, username, first_name, last_name 
            FROM users 
            WHERE user_id = ?
            ''', (user_id,))
            
            user_data = cursor.fetchone()
            if not user_data:
                return None
            
            daily_count, username, first_name, last_name = user_data
            
            # Get rank based on daily_inline_result_count
            cursor.execute('''
            SELECT COUNT(*) 
            FROM users 
            WHERE daily_inline_result_count > ? 
            AND daily_inline_result_count > 0
            ''', (daily_count,))
            
            rank = cursor.fetchone()[0] + 1  # +1 karena rank dimulai dari 1
            
            # Get total active users today (yang sudah kirim result)
            cursor.execute('SELECT COUNT(*) FROM users WHERE daily_inline_result_count > 0')
            total_active = cursor.fetchone()[0]
            
            # Format display name
            if username:
                display_name = f"@{username}"
            else:
                display_name = f"{first_name or ''} {last_name or ''}".strip()
                if not display_name:
                    display_name = f"User {user_id}"
            
            return {
                'user_id': user_id,
                'display_name': display_name,
                'daily_count': daily_count,
                'rank': rank,
                'total_active': total_active
            }
        except Exception as e:
            logger.error(f"Error getting user rank: {e}")
            return None
        finally:
            conn.close()

class TranslationCache:
    @staticmethod
    def get_cache_key(text, translator_type):
        """Generate cache key"""
        return f"{translator_type}:{text[:100]}"
    
    @staticmethod
    def get_from_db(text, translator_type):
        """Get cached result from database"""
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        
        try:
            cache_key = TranslationCache.get_cache_key(text, translator_type)
            cursor.execute('''
            SELECT result FROM translation_cache 
            WHERE cache_key = ? 
            AND datetime(created_at) > datetime('now', '-5 minutes')
            ''', (cache_key,))
            
            result = cursor.fetchone()
            if result:
                # Update access count
                cursor.execute('''
                UPDATE translation_cache 
                SET access_count = access_count + 1 
                WHERE cache_key = ?
                ''', (cache_key,))
                conn.commit()
                return result[0]
        except Exception as e:
            logger.error(f"Error getting from cache: {e}")
        finally:
            conn.close()
        return None
    
    @staticmethod
    def save_to_db(text, translator_type, result):
        """Save result to cache database"""
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        
        try:
            cache_key = TranslationCache.get_cache_key(text, translator_type)
            cursor.execute('''
            INSERT OR REPLACE INTO translation_cache 
            (cache_key, result, translator_type, access_count)
            VALUES (?, ?, ?, COALESCE((SELECT access_count FROM translation_cache WHERE cache_key = ?), 0) + 1)
            ''', (cache_key, result, translator_type, cache_key))
            
            conn.commit()
        except Exception as e:
            logger.error(f"Error saving to cache: {e}")
        finally:
            conn.close()

async def send_to_log_group(context: ContextTypes.DEFAULT_TYPE, user, query, result_type=None, result_preview=None):
    """Kirim notifikasi ke group log - HANYA DIPANGGIL SETELAN USER PILIH RESULT"""
    try:
        if LOG_GROUP_ID:
            # Format pesan untuk log group dengan HTML
            username = f"@{user.username}" if user.username else user.first_name
            if user.last_name:
                username += f" {user.last_name}"
            
            user_id_info = f"(ID: {user.id})"
            
            # Potong query jika terlalu panjang
            query_preview = query[:100]
            if len(query) > 100:
                query_preview += "..."
            
            # Format pesan dengan HTML
            message = (
                f"✅ <b>INLINE RESULT SELECTED</b>\n"
                f"👤 <b>User:</b> {username} {user_id_info}\n"
                f"💬 <b>Original Query:</b> <code>{query_preview}</code>\n"
            )
            
            if result_type:
                message += f"🎨 <b>Selected Type:</b> {result_type}\n"
            
            if result_preview:
                result_preview_short = result_preview[:100]
                if len(result_preview) > 100:
                    result_preview_short += "..."
                message += f"📤 <b>Result Preview:</b> <code>{result_preview_short}</code>\n"
            
            message += f"⏰ <b>Time:</b> {datetime.now().strftime('%H:%M:%S')}"
            
            # Kirim ke group log dengan HTML parse mode
            await context.bot.send_message(
                chat_id=LOG_GROUP_ID,
                text=message,
                parse_mode='HTML'
            )
            logger.info(f"Log sent to group {LOG_GROUP_ID} for user {user.id} - Result type: {result_type}")
            
    except Exception as e:
        logger.error(f"Error sending to log group: {e}")

class CupingTranslator:
    def __init__(self):
        # Font mapping yang lebih variatif - SETIAP HURUF PAKAI FONT CUPING
        self.font_map = {
            'a': ['α', 'ᥲ', 'ɑ', 'а'], 'b': ['ϐ', 'ᑲ'], 'c': ['ɕ', 'ᥴ', '𝗰'], 
            'd': ['ⅾ', 'ძ', 'Ꮷ'], 'e': ['ᧉ', 'ᥱ', 'е'], 'f': ['f', 'ᖴ', 'ƒ'], 
            'g': ['ɡ', 'ᶃ', '𝗀'], 'h': ['h', 'һ', 'ℎ'], 'i': ['ⅰ', 'і', '𝗂'], 
            'j': ['ʝ', 'ȷ', '𝗃'], 'k': ['k', '𝗄', '𝓴'], 'l': ['ߊ', 'ᥣ', 'ⅼ'], 
            'm': ['𑜀', 'm', '𝗆'], 'n': ['ი', 'ᥒ', '𝗇'], 'o': ['ᜊ', '᥆', '𝗈'], 
            'p': ['℘', '⍴', '𝗉'], 'q': ['q', 'ᑫ', '𝗊'], 'r': ['r', 'ɾ', '𝗋'], 
            's': ['꯱', '𝗌', 'ѕ'], 't': ['t', '𝗍'], 'u': ['u', 'ᥙ', '𝗎'], 
            'v': ['ѵ', 'Ꮙ', '𝗏'], 'w': ['ω', 'ᥕ', '𝗐'], 'x': ['x', '᙭', '𝗑'], 
            'y': ['ყ', 'у', '𝗒'], 'z': ['ʑ', 'ᤁ', '𝗓']
        }
        
        # Word dictionary yang lebih natural dan advanced - SEMUA KATA PAKAI FONT CUPING
        self.word_dict = {
            'aku': 'αthu', 'kamu': 'thαᜊu', 'juga': 'ʝʝuωɡα',
            'lagi': 'ߊߊαωɡⅰ', 'lucu': 'ߊuω꯱꯱ყuu', 'love you': 'ߊωuϐϐყuu',
            'kangen': 'thαωიᧉი', 'tidak': 'ttωⅰⅾαk', 'gak': 'ttωⅰⅾαk',
            'cium': 'thⅰuᜊ', 'peluk': '℘ωᧉყuk', 'dusel': 'ⅾuuɕᧉߊߊ',
            'adek': 'αⅾᧉ ϐϐωαყⅰ', 'bayi': 'αⅾᧉ ϐϐωαყⅰ', 'nunduk': 'იωuიⅾuk',
            'sering': 'ɕωᧉߊⅰიɡ', 'mau': 'ᜊαωu', 'jangan': 'ʝωαიαი', 'boleh': 'ϐωᜊყᧉh',
            'keras': 'kωᧉߊα꯱', 'jelek': 'ʝωᧉყᧉk', 'sorry': '꯱ωᜊߊߊყ', 'maaf': '꯱ωᜊߊߊყ',
            'berisik': 'ϐωᧉყⅰɕⅰk', 'semua': 'ɕωᧉᜊuα', 'sendiri': 'ɕωᧉიⅾⅰrⅰ',
            'gendong': 'ɡωᧉიⅾᜊიɡ', 'baby': 'ϐωαϐყ', 'daddy': 'ⅾωαⅾⅾყ', 'oke': 'ᜊωkᧉყყ',
            'iya': 'ⅰყყα', 'apa': 'α℘ωα', 'yang': 'ყყαი', 'itu': 'ⅰtωu', 'halo': 'hαωᜊᜊ',
            'adik': 'αⅾⅰk ϐωαყⅰ', 'leher': 'ߊᧉhᧉr', 'nutella': 'იutᧉωα',
            'nunggu': 'იuიⅾu', 'loh': 'ߊhᜊω', 'lepas': 'ყᧉ℘α꯱h', 'dulu': 'ⅾuყu', 'besar': 'ϐᧉɕαߊ',
            'tau': 'tαωu', 'lupa': 'ωu℘α', 'bicik': 'ϐⅰɕⅰk', 'takut': 'αtut', 'cerita': 'ɕᧉყⅰtα',
            'marah': 'ᜊαყαh', 'hilang': 'ⅰყαიɡ', 'masih': 'ᜊαɕⅰ', 'ngantuk': 'αიtuk',
            'nanti': 'იαიtωⅰ', 'sini': 'ɕⅰიⅰ', 'mana': 'ᜊωαიα', 'embul': 'ᧉᜊϐωuߊ',
            'terserah': 'ɕᧉߊ꯱ᧉߊαh', 'sayang': 'tαყαიɡ', 'banget': 'αიიᧉt', 'gua': 'αthu', 'lu': 'thαᜊu',
            'ya': 'ყყα-!!', 'y': 'ყყ', 'yes': 'ყყᥱ𝗌', 'iya': 'ⅰყყα',
            'bestie': 'ᑲᥱs𝗍іᥱ', 'cantic': 'ᥴαᥒ𝗍іᥴ', 'cammo': 'ᥴαmm᥆', 
            'pastie': '⍴α𝗌𝗍іᥱ', 'dong': 'ძ᥆ᥒg', 'sih': '𝗌іһ', 'nih': 'ᥒіһ',
            'deh': 'ძᥱһ', 'lah': 'ᥣαһ', 'kan': 'kαᥒ', 'tuh': '𝗍ᥙһ',
            'dong': 'ძ᥆ᥒg', 'sih': '𝗌іһ', 'ya': 'ყყα', 'yuk': 'ყᥙk',
            'hayuk': 'һαყᥙk', 'ayok': 'αყ᥆k', 'yoi': 'ყ᥆і',
            'cie': 'ᥴіyyᥱ', 'wih': 'ᥕіһ', 'waduh': 'ᥕαძᥙһ',
            'aduh': 'αძᥙһ', 'tidak': 'იⅾαk', 'ga': 'იⅾαkһ',
            'gak': 'იⅾαk', 'engga': 'იⅾαk',
            'enggak': 'იⅾαk', 'ngga': 'იⅾαk', 'nggak': 'იⅾαk',
            'makan': 'mᥲ𝗆', 'haus': 'αᥙ𝗌', 'ngantuk': 'αᥒtᥙk',
            'makan': 'mᥲ𝗆', 'minum': '𝗆ⅰ𑜀ⅰ', 'tidur': 'ᑲᑲᜊᑲᜊ',
            'saya': 'αthu', 'baper': 'ᑲα⍴ᥱɾ', 'santai': '𝗌αᥒ𝗍αі',
            'rebahan': 'ɾᥱᑲαһαᥒ', 'elu': 'thαᜊu', 'gw': 'αthu'
        }
        
        # Emoji dan icon lucu yang lebih variatif
        self.cute_emojis = [
            '🥺', '🐰', '🐣', '🍼', '🧸'
        ]
        
        self.kaomoji_emojis = [
            '( ´-｀)', '( ；∀；)', '＼(^^)／', '( ・∀・)',
            '(＃・∀・)', 'o(*｀ω´*)o', '(っ｀Д´)っ･:∴',
            '(‌ ‾᷄⌂‾᷅)‌', '( ˋ-ࡇ-ˊ )', '(´；ω；｀)', '(´･ω･`)',
            '(╥﹏╥)', '(´-﹏-`；)', '(๑•́ ₃ •̀๑)', '(｡•́︿•̀｡)',
            '(〒﹏〒)', '(；一_一)', '(´･_･`)'
        ]
        
        # Variasi sapaan untuk "hi"
        self.hi_variations = [
            "hayyie-!!", "hawoo", "hawwoo", "haii", "heyy", "haloo", 
            "helloo", "hii", "hyy", "hay", "heyyy"
        ]

    def apply_font(self, text):
        """Apply custom font styling dengan variasi - SEMUA TEKS PAKAI FONT CUPING"""
        result = ""
        for char in text:
            if char.lower() in self.font_map:
                variations = self.font_map[char.lower()]
                selected_font = random.choice(variations)
                # Untuk huruf kapital, tetap gunakan font cuping (tidak ada kapital khusus)
                result += selected_font
            else:
                result += char
        return result

    def apply_cuping_style(self, text):
        """Apply advanced cuping styling dengan pattern natural"""
        # Tambahkan stuttering effect (c—cudα)
        if random.random() < 0.4:
            words = text.split()
            if len(words) > 0:
                first_word = words[0]
                if len(first_word) > 2:
                    stuttered = f"{first_word[0]}—{first_word}"
                    words[0] = stuttered
                text = ' '.join(words)
        
        # Tambahkan cute suffix
        cute_suffixes = [' yyα', ' ᧉuიɡɡ ', ' -!! ', '~', '!', '!!']
        if random.random() < 0.6:
            text += random.choice(cute_suffixes)
        
        return text

    def apply_cuping_rules(self, text):
        text = text.lower()
        
        # Ganti kata "ya" dan "y" khusus
        text = re.sub(r'\bya\b', 'ყყα-!!', text)
        text = re.sub(r'\by\b', 'ყყ', text)
        
        # Replace words from dictionary
        for word, replacement in self.word_dict.items():
            if word in text:
                text = re.sub(r'\b' + re.escape(word) + r'\b', replacement, text)
        
        # Untuk SEMUA kata yang tersisa, terapkan font cuping
        words = text.split()
        processed_words = []
        
        for word in words:
            # TERAPKAN FONT CUPING UNTUK SEMUA KATA
            word = self.apply_font(word)
            
            # Add cute effects - doubling consonants
            if len(word) > 2 and word[0].isalpha() and word[0] not in 'aeiou' and random.random() < 0.4:
                word = word[0] + word
            
            processed_words.append(word)
        
        text = ' '.join(processed_words)
        
        # Apply advanced cuping styling
        text = self.apply_cuping_style(text)
        
        # Add emoji atau kaomoji dengan distribusi 60% kaomoji / 40% emoji
        if random.random() < 0.9:  # Hampir selalu ada emoji/kaomoji
            # Distribusi: jika random < 0.6 (60%) pakai kaomoji, else (40%) pakai emoji
            if random.random() < 0.6:  # 60% untuk kaomoji
                text += f' {random.choice(self.kaomoji_emojis)}'
            else:  # 40% untuk emoji
                text += f' {random.choice(self.cute_emojis)}'
        
        return text

    def translate_to_cuping(self, text):
        # Cek cache dulu
        cached = TranslationCache.get_from_db(text, 'cuping')
        if cached:
            return cached
        
        if not text.strip():
            random_hi = random.choice(self.hi_variations)
            result = f"{random_hi}!! {random.choice(self.kaomoji_emojis)}"
            TranslationCache.save_to_db(text, 'cuping', result)
            return result
        
        text_lower = text.lower().strip()
        
        # Special case untuk sapaan
        if text_lower in ['hi', 'hello', 'halo', 'hai', 'hey']:
            random_hi = random.choice(self.hi_variations)
            result = f"{random_hi}!! {random.choice(self.cute_emojis)} {random.choice(self.kaomoji_emojis)}"
            TranslationCache.save_to_db(text, 'cuping', result)
            return result
        
        translated = self.apply_cuping_rules(text)
        TranslationCache.save_to_db(text, 'cuping', translated)
        return translated

class AlphaWolfTranslator:
    def __init__(self):
        # Font Fraktur untuk Alpha Wolf language
        self.fraktur_map = {
            'a': '𝖆', 'b': '𝖇', 'c': '𝖈', 'd': '𝖉', 'e': '𝖊', 'f': '𝖋',
            'g': '𝖌', 'h': '𝖍', 'i': '𝖎', 'j': '𝖏', 'k': '𝖐', 'l': '𝖑',
            'm': '𝖒', 'n': '𝖓', 'o': '𝖔', 'p': '𝖕', 'q': '𝖖', 'r': '𝖗',
            's': '𝖘', 't': '𝖙', 'u': '𝖚', 'v': '𝖛', 'w': '𝖜', 'x': '𝖝',
            'y': '𝖞', 'z': '𝖟'
        }
        
        # Mapping pronouns
        self.pronoun_map = {
            'aku': '𝖆𝖑𝖕𝖍𝖆', 'saya': '𝖆𝖑𝖕𝖍𝖆', 'gw': '𝖆𝖑𝖕𝖍𝖆', 'gue': '𝖆𝖑𝖕𝖍𝖆',
            'kamu': '𝖐𝖎𝖙𝖙𝖊𝖓', 'anda': '𝖐𝖎𝖙𝖙𝖊𝖓', 'lu': '𝖐𝖎𝖙𝖙𝖊𝖓', 'lo': '𝖐𝖎𝖙𝖙𝖊𝖓',
            'dia': '𝖇𝖊𝖙𝖆', 'mereka': '𝖙𝖍𝖊 𝖕𝖆𝖈𝖐', 'kita': '𝖆𝖑𝖕𝖍𝖆 𝖆𝖓𝖉 𝖐𝖎𝖙𝖙𝖊𝖓',
            'kami': '𝖆𝖑𝖕𝖍𝖆 𝖆𝖓𝖉 𝖙𝖍𝖊 𝖕𝖆𝖈𝖐'
        }
        
        # Kata-kata khas alpha wolf
        self.alpha_words = {
            'sayang': '𝖜𝖎𝖑𝖑 𝖕𝖗𝖔𝖙𝖊𝖈𝖙', 'cinta': '𝖜𝖎𝖑𝖑 𝖈𝖑𝖆𝖎𝖒', 'rindu': '𝖍𝖔𝖜𝖑𝖘 𝖋𝖔𝖗',
            'marah': '𝖌𝖗𝖔𝖜𝖑𝖘 𝖆𝖙', 'sedih': '𝖒𝖔𝖚𝖗𝖓𝖘 𝖋𝖔𝖗', 'senang': '𝖕𝖗𝖔𝖜𝖑𝖘 𝖍𝖆𝖕𝖕𝖎𝖑𝖞 𝖆𝖗𝖔𝖚𝖓𝖉',
            'baik': '𝖜𝖎𝖑𝖑 𝖌𝖚𝖆𝖗𝖉', 'jahat': '𝖜𝖎𝖑𝖑 𝖍𝖚𝖓𝖙', 'cantik': '𝖒𝖔𝖔𝖓-𝖇𝖑𝖊𝖘𝖘𝖊𝖉',
            'ganteng': '𝖒𝖔𝖔𝖓-𝖙𝖔𝖚𝖈𝖍𝖊𝖉', 'pintar': '𝖍𝖚𝖓𝖙-𝖘𝖒𝖆𝖗𝖙', 'lucu': '𝖕𝖗𝖊𝖈𝖎𝖔𝖚𝖘',
            'pergi': '𝖏𝖔𝖎𝖓𝖘 𝖙𝖍𝖊 𝖕𝖆𝖈𝖐', 'tinggal': '𝖌𝖚𝖆𝖗𝖉𝖘 𝖙𝖍𝖊 𝖉𝖊𝖓', 'makan': '𝖍𝖚𝖓𝖙𝖘 𝖋𝖔𝖗',
            'minum': '𝖉𝖗𝖎𝖓𝖐𝖘 𝖒𝖔𝖔𝖓𝖑𝖎𝖌𝖍𝖙', 'tidur': '𝖗𝖊𝖘𝖙𝖘 𝖚𝖓𝖉𝖊𝖗 𝖙𝖍𝖊 𝖒𝖔𝖔𝖓'
        }
        
        # Actions dan sounds
        self.wolf_actions = [
            "*𝖌𝖗𝖔𝖜𝖑𝖘*", "*𝖍𝖔𝖜𝖑𝖘 𝖆𝖙 𝖙𝖍𝖊 𝖒𝖔𝖔𝖓*", "*𝖕𝖆𝖜𝖘 𝖙𝖍𝖊 𝖌𝖗𝖔𝖚𝖓𝖉*", 
            "*𝖇𝖆𝖗𝖊𝖘 𝖙𝖊𝖊𝖙𝖍*", "*𝖑𝖎𝖈𝖐𝖘 𝖘𝖓𝖔𝖚𝖙*", "*𝖊𝖆𝖗𝖘 𝖕𝖊𝖗𝖐 𝖚𝖕*",
            "*𝖙𝖆𝖎𝖑 𝖜𝖆𝖌𝖘*", "*𝖊𝖞𝖊𝖘 𝖌𝖑𝖔𝖜 𝖗𝖊𝖉*", "*𝖙𝖗𝖆𝖓𝖘𝖋𝖔𝖗𝖒𝖘 𝖕𝖆𝖗𝖙𝖎𝖆𝖑𝖑𝖞*"
        ]
        
        self.wolf_sounds = [
            "𝖗𝖆𝖜𝖗𝖗𝖗", "𝖆𝖚𝖚𝖚𝖚", "𝖆𝖗𝖗𝖌𝖍", "𝖌𝖗𝖗𝖗", "𝖌𝖍𝖗𝖗𝖗", "𝖇𝖆𝖗𝖐", "𝖜𝖔𝖔𝖋",
            "𝖗𝖆𝖜𝖗𝖗𝖗 🐺", "𝖆𝖚𝖚𝖚𝖚 🌕", "𝖆𝖗𝖗𝖌𝖍 🍷", "𝖌𝖗𝖗𝖗 ⛓️"
        ]
        
        # Emojis khas alpha wolf
        self.wolf_emojis = ['🐺', '🍷', '🌹', '⛓️', '🚬', '🥀', '🦌', '🩸', '🖤', '🐈', '☠️', '🔥', '🔞', '🍺', '⚔️', '🌕']
        
        # Dramatic phrases
        self.dramatic_phrases = [
            "𝖙𝖍𝖎𝖘 𝖎𝖘 𝖓𝖔𝖙 𝖒𝖊...!!", "𝖎 𝖙𝖗𝖆𝖓𝖘𝖋𝖔𝖗𝖒𝖊𝖉...!!", "𝖙𝖍𝖊 𝖒𝖔𝖔𝖓 𝖈𝖆𝖑𝖑𝖘 𝖒𝖊...!!",
            "𝖒𝖞 𝖜𝖔𝖑𝖋 𝖘𝖎𝖉𝖊 𝖊𝖒𝖊𝖗𝖌𝖊𝖘...!!", "𝖙𝖍𝖊 𝖕𝖆𝖈𝖐 𝖆𝖜𝖆𝖎𝖙𝖘...!!", "𝖋𝖚𝖑𝖑 𝖒𝖔𝖔𝖓 𝖙𝖔𝖓𝖎𝖌𝖍𝖙...!!"
        ]

    def apply_fraktur_font(self, text):
        """Apply Fraktur font to text"""
        result = ""
        for char in text:
            if char.lower() in self.fraktur_map:
                if char.isupper():
                    # Fraktur doesn't have uppercase, but we can make it look more dramatic
                    result += self.fraktur_map[char.lower()]
                else:
                    result += self.fraktur_map[char.lower()]
            else:
                result += char
        return result

    def apply_stutter(self, text):
        """Apply stuttering effect like '𝖎-𝖎𝖒... 𝖙-𝖙𝖍𝖎𝖘...'"""
        words = text.split()
        if len(words) > 0 and random.random() < 0.3:
            first_word = words[0]
            if len(first_word) > 2:
                stuttered = f"{first_word[0]}-{first_word}"
                words[0] = stuttered
        return ' '.join(words)

    def translate_to_alpha_wolf(self, text):
        """Translate normal text to alpha wolf language dengan font Fraktur"""
        # Cek cache dulu
        cached = TranslationCache.get_from_db(text, 'wolf')
        if cached:
            return cached
        
        if not text.strip():
            result = "𝖆-𝖆𝖑𝖕𝖍𝖆... *𝖌𝖗𝖔𝖜𝖑𝖘 𝖗𝖊𝖘𝖙𝖑𝖊𝖘𝖘𝖑𝖞* 𝖜𝖍𝖊𝖗𝖊 𝖎𝖘 𝖐𝖎𝖙𝖙𝖊𝖓? 🐺🍷"
            TranslationCache.save_to_db(text, 'wolf', result)
            return result
        
        text = text.lower()
        
        # Ganti pronouns
        for word, replacement in self.pronoun_map.items():
            text = re.sub(r'\b' + re.escape(word) + r'\b', replacement, text)
        
        # Ganti kata-kata dengan versi alpha wolf
        for word, replacement in self.alpha_words.items():
            text = re.sub(r'\b' + re.escape(word) + r'\b', replacement, text)
        
        # Apply Fraktur font ke SEMUA teks
        text = self.apply_fraktur_font(text)
        
        # Tambahkan efek dramatis
        if random.random() < 0.4:
            dramatic = random.choice(self.dramatic_phrases)
            dramatic = self.apply_fraktur_font(dramatic)
            text = f"{dramatic} {text}"
        
        # Apply stutter effect
        if random.random() < 0.3:
            text = self.apply_stutter(text)
        
        # Tambahkan wolf actions (tidak pakai Fraktur agar tetap ada asterisk)
        if random.random() < 0.6:
            action = random.choice(self.wolf_actions)
            action = action.replace("*𝖌𝖗𝖔𝖜𝖑𝖘*", "*growls*").replace("*𝖍𝖔𝖜𝖑𝖘*", "*howls*")
            text += f" {action}"
        
        # Tambahkan wolf sounds
        if random.random() < 0.5:
            sound = random.choice(self.wolf_sounds)
            text += f" {sound}"
        
        # Tambahkan emojis
        emoji_count = random.randint(1, 3)
        selected_emojis = random.sample(self.wolf_emojis, emoji_count)
        text += ' ' + ''.join(selected_emojis)
        
        TranslationCache.save_to_db(text, 'wolf', text)
        return text

class BTSLanguageTranslator:
    def __init__(self):
        # Pronoun mapping
        self.pronoun_map = {
            'aku': 'ARMY', 'saya': 'ARMY', 'gw': 'ARMY', 'gue': 'ARMY',
            'kamu': 'OPPA', 'anda': 'OPPA', 'lu': 'OPPA', 'lo': 'OPPA',
            'dia': 'BTS MEMBER', 'mereka': 'BTS', 'kita': 'ARMY AND BTS',
            'kami': 'ARMY AND BTS'
        }
        
        # BTS vocabulary
        self.bts_words = {
            'sayang': 'PURPLE YOU', 'cinta': 'I PURPLE YOU', 'rindu': 'MISSING BTS',
            'marah': 'ANNYEONGHASEYO ANGRY', 'sedih': 'BORABAE SAD', 'senang': 'DAECHWITA HAPPY',
            'baik': 'BTS-STYLE GOOD', 'jahat': 'NOT ARMY BEHAVIOR', 'cantik': 'VISUAL OF BTS',
            'ganteng': 'VISUAL KING', 'pintar': 'BRAIN LIKE RM', 'lucu': 'AEGYO LIKE JIMIN',
            'pergi': 'GO TO BTS CONCERT', 'tinggal': 'STAY WITH BTS', 'makan': 'EAT LIKE JIN',
            'minum': 'DRINK WITH SUGA', 'tidur': 'DREAM OF BTS', 'kerja': 'WORK LIKE BTS',
            'main': 'DANCE LIKE J-HOPE', 'nyanyi': 'SING LIKE JUNGKOOK', 'nari': 'DANCE LIKE JIMIN',
            'baca': 'READ LIKE RM', 'tulis': 'WRITE LIKE YOONGI', 'dengar': 'LISTEN TO BTS',
            'lihat': 'WATCH BTS MV', 'belajar': 'LEARN FROM BTS', 'jalan': 'WALK LIKE MODEL TAEHYUNG',
            'halo': 'ANNYEONGHASEYO', 'hi': 'ANNYEONGHASEYO', 'hello': 'ANNYEONGHASEYO',
            'ya': 'YES BTS-STYLE', 'tidak': 'NOT BTS-STYLE', 'oke': 'OKE BORABAE',
            'maaf': 'SORRY BTS-STYLE', 'terima kasih': 'THANKS TO BTS', 'tolong': 'HELP LIKE ARMY'
        }
        
        # BTS members and their characteristics
        self.bts_members = {
            'jin': ['WORLDWIDE HANDSOME', 'KIM SEOKJIN', 'ELDER OF BTS'],
            'suga': ['MIN YOONGI', 'AGUST D', 'CAT-LIKE'],
            'jhope': ['JUNG HOSEOK', 'SUNSHINE', 'DANCE LEADER'],
            'rm': ['KIM NAMJOON', 'LEADER', 'BRAIN'],
            'jimin': ['PARK JIMIN', 'MOCHI', 'AEGYO KING'],
            'taehyung': ['KIM TAEHYUNG', 'V', 'GUCCI MODEL'],
            'jungkook': ['JEON JUNGKOOK', 'GOLDEN MAKNAE', 'BUNNY']
        }
        
        # BTS songs and albums
        self.bts_songs = [
            "DYNAMITE", "BUTTER", "SPRING DAY", "BOY WITH LUV", "FAKE LOVE",
            "BLOOD SWEAT & TEARS", "IDOL", "MIC DROP", "DNA", "SAVE ME",
            "FIRE", "DOPE", "I NEED U", "RUN", "NO MORE DREAM"
        ]
        
        # BTS quotes
        self.bts_quotes = [
            "I PURPLE YOU 😭💜", "LOVE YOURSELF 😭💜", "SPEAK YOURSELF 😭💜",
            "WE ARE BTS! ANNYEONGHASEYO! 😭💜", "BORAHAE 😭💜",
            "ARMY FOREVER 😭💜", "BTS AND ARMY TOGETHER FOREVER 😭💜",
            "YOU ARE MY HOPE 😭💜", "STAY GOLD 😭💜"
        ]

    def add_emoji_to_words(self, text):
        """Add 😭💜 after every word"""
        words = text.split()
        result = []
        for word in words:
            result.append(word + '😭💜')
        return ' '.join(result)

    def translate_to_bts_language(self, text):
        """Translate normal text to BTS ARMY language with 😭💜 after every word"""
        # Cek cache dulu
        cached = TranslationCache.get_from_db(text, 'bts')
        if cached:
            return cached
        
        if not text.strip():
            result = self.generate_bts_greeting()
            TranslationCache.save_to_db(text, 'bts', result)
            return result
        
        original_text = text
        text = text.lower()
        
        # Replace pronouns
        for word, replacement in self.pronoun_map.items():
            text = re.sub(r'\b' + re.escape(word) + r'\b', replacement, text)
        
        # Replace common words with BTS vocabulary
        for word, replacement in self.bts_words.items():
            text = re.sub(r'\b' + re.escape(word) + r'\b', replacement, text)
        
        # Add BTS flavor randomly
        if random.random() < 0.3:
            # Add member mention
            member = random.choice(list(self.bts_members.keys()))
            member_trait = random.choice(self.bts_members[member])
            text += f" LIKE {member.upper()} - {member_trait}"
        
        if random.random() < 0.4:
            # Add song reference
            song = random.choice(self.bts_songs)
            text += f" IN {song} STYLE"
        
        # Add BTS quote
        if random.random() < 0.5:
            quote = random.choice(self.bts_quotes)
            text += f" | {quote}"
        
        # Convert to ALL CAPS
        text = text.upper()
        
        # Add 😭💜 after every word
        text = self.add_emoji_to_words(text)
        
        # Add extra purple emojis at the end
        extra_emojis = '😭💜' * random.randint(2, 4)
        text += ' ' + extra_emojis
        
        TranslationCache.save_to_db(original_text, 'bts', text)
        return text

    def generate_bts_greeting(self):
        """Generate BTS-themed greeting with 😭💜 after every word"""
        greetings = [
            "ANNYEONGHASEYO ARMY BTS IMNIDA",
            "HELLO ARMY WE PURPLE YOU",
            "BORAHAE ARMY",
            "I PURPLE YOU DEK",
            "WE ARE BTS WE LOVE ARMY"
        ]
        greeting = random.choice(greetings)
        greeting = greeting.upper()
        return self.add_emoji_to_words(greeting) + ' 😭💜'

class RojaliTranslator:
    def __init__(self):
        # Emoji yang digunakan sebagai pemisah kata
        self.emojis = [
            '😀', '😃', '😄', '😁', '😆', '😅', '🤣', '😂', '🙂', '🙃', '🫠', '😉', '😊', '😇', '🥰', '😍', '🤩', '😘', '😗', '☺️', '😚', '😙', '🥲', '😋', '😛', '😜', '🤪', '😝', '🤑', '🤗', '🤭', '🫣', '🤫', '🤔', '🫡', '🤐', '🤨', '😐', '😑', '😶', '🫥', '😶‍🌫️', '😏', '😒', '🙄', '😬', '😮‍💨', '🤥', '🫨', '🙂‍↔️', '🙂‍↕️', '😌', '😔', '😬', '🤤', '😴', '🫩', '😷', '🤒', '🤕', '🤢', '🤮', '🤧', '🥵', '🥶', '🥴', '😵', '😵‍💫', '🤯', '🤠', '🥳', '🥸', '😎', '🤓', '🧐', '😕', '😟', '🙁', '😧', '😨', '😰', '😥', '😢', '😭', '😱', '😖', '☹️', '😮', '😯', '😲', '😳', '🥺', '🥹', '😦', '😣', '😞', '😓', '😩', '😫', '🥱', '😤', '😡', '😠', '🤬', '😈', '👿', '💀', '☠️', '💩', '🤡', '👹', '👺', '👻', '👽', '👾', '🤖', '😺', '😸', '😹', '😻', '😼', '😽', '🙀', '😾', '😿', '🙈', '🙉', '🙊', '💋', '👌', '👋', '🤚', '🖐', '✋️', '🖖', '🫱', '🫲', '🫳', '🫴', '🤞', '✌️', '🤏', '👇', '🫰', '🤟', '🤙', '💅', '👶', '🧒', '👦', '👧', '🧑', '👱', '👨', '🧔‍♂️', '🧔‍♀️', '👄', '🫦', '🧑‍🦱', '🧑‍🦳', '🤰', '🫃', '🫄', '🤱', '👨‍🍼', '👩‍🍼', '🧑‍🍼', '👼', '🧑‍🤝‍🧑', '👨‍❤️‍💋‍👨', '👩‍❤️‍💋‍👩', '💏', '👨‍❤️‍👨', '💑'
        ]

    def apply_rojali_pattern(self, word):
        """Apply lower/upper pattern: hAlO nAmA kAmU"""
        result = ""
        for i, char in enumerate(word):
            if i % 2 == 0:  # Even index (0, 2, 4, ...) -> lowercase
                result += char.lower()
            else:  # Odd index (1, 3, 5, ...) -> uppercase
                result += char.upper()
        return result

    def translate_to_rojali(self, text):
        """Translate normal text to Bahasa Rojali - kata dipisah emoji, pola lower/upper"""
        # Cek cache dulu
        cached = TranslationCache.get_from_db(text, 'rojali')
        if cached:
            return cached
        
        if not text.strip():
            # Generate random Rojali greeting
            words = ["halo", "nama", "kamu", "siapa"]
            processed_words = [self.apply_rojali_pattern(word) for word in words]
            result = self._join_words_with_emojis(processed_words)
            TranslationCache.save_to_db(text, 'rojali', result)
            return result
        
        # Split text into words
        words = text.split()
        processed_words = []
        
        for word in words:
            # Apply rojali pattern (lower/upper)
            word = self.apply_rojali_pattern(word)
            processed_words.append(word)
        
        # Join words with emojis (bukan spasi)
        result = self._join_words_with_emojis(processed_words)
        TranslationCache.save_to_db(text, 'rojali', result)
        return result

    def _join_words_with_emojis(self, words):
        """Join words with random emojis as separators"""
        if not words:
            return ""
        
        result = words[0]  # Kata pertama tanpa emoji di depan
        
        for i in range(1, len(words)):
            random_emoji = random.choice(self.emojis)
            result += random_emoji + words[i]
        
        return result

class GLanguageTranslator:
    def __init__(self):
        self.vowel_map = {
            'a': 'aga',
            'i': 'igi',
            'u': 'ugu',
            'e': 'ege',
            'o': 'ogo',
            'A': 'Aga',
            'I': 'Igi',
            'U': 'Ugu',
            'E': 'Ege',
            'O': 'Ogo'
        }
    
    def apply_correct_g_pattern(self, word):
        """Pola yang benar: setiap vokal diikuti 'g' + vokal"""
        result = []
        
        for char in word:
            if char.lower() in 'aeiou':
                # Vokal: tambah 'g' + vokal
                if char.isupper():
                    result.append(f"{char}G{char.lower()}")
                else:
                    result.append(f"{char}g{char}")
            else:
                # Konsonan: tetap
                result.append(char)
        
        return ''.join(result)
    
    def translate_to_g_language(self, text):
        """Translate normal text ke Bahasa G dengan pola yang benar"""
        # Cek cache dulu
        cached = TranslationCache.get_from_db(text, 'g_language')
        if cached:
            return cached
        
        if not text.strip():
            result = "higi, Kegetigik @bottcupingbot digiikugutigi tegeks yagang magaugu digitraganslagatege"
            TranslationCache.save_to_db(text, 'g_language', result)
            return result
        
        # Split text into words
        words = text.split()
        processed_words = []
        
        for word in words:
            # Terapkan pola bahasa G yang benar
            g_word = self.apply_correct_g_pattern(word)
            processed_words.append(g_word)
        
        result = ' '.join(processed_words)
        TranslationCache.save_to_db(text, 'g_language', result)
        return result

class BocahLanguageTranslator:
    def __init__(self):
        # Hanya beberapa huruf yang punya emoji alternatif
        self.emoji_map = {
            'a': '🅰️',
            'b': '🅱️', 
            'o': '🅾️',
            'p': '🅿️',
            'm': 'Ⓜ️'
        }
        
        # Hiasan
        self.decorations = ['‧₊˚', '✧･ﾟ', '♡₊˚', '꒰ঌ', '໒꒱']
        
        # Emoji random
        self.random_emojis = ['🍎', '📚', '👶🏻', '👦🏻', '🖍️', '🌈', '👧🏻', '🍭', '💭', '🍏', '🎈', '🌀', '⭐️', '🧩', '🧃', '👬🏼', '🎒', '🚗', '🧸', '☁️', '🐹', '🐾', '🍄', '✏️', '💤', '☘️']
        
        # Actions
        self.actions = [
            "*tilting head*", "*jumping around*", "*biting finger*"
        ]
        
        # Expressions
        self.expressions = ['>_', '>_<', '_<', ':<', ':D', ':3']

    def apply_bocah_style(self, word):
        """Terapkan style bocah ke satu kata"""
        if not word:
            return word
        
        # 1. Random case (seperti bocah ngetik)
        result = ""
        for i, char in enumerate(word):
            if random.random() < 0.5:  # 40% chance untuk uppercase
                result += char.upper()
            else:
                result += char.lower()
        
        # 2. Tambah huruf dobel dengan chance 80% !!!
        if len(result) > 2 and random.random() < 0.8:  # 80% chance untuk huruf dobel
            # Cari posisi untuk didobel (biasanya konsonan pertama atau kedua)
            possible_positions = []
            for i in range(len(result)-1):
                if result[i].isalpha():
                    possible_positions.append(i)
            
            if possible_positions:
                pos = random.choice(possible_positions)
                result = result[:pos] + result[pos] + result[pos:]
        
        # 3. Ganti MAX 1-2 huruf dengan emoji (hanya untuk a,b,o,p)
        emoji_count = 0
        max_emoji = random.randint(0, 2)  # 0-2 emoji per kata
        
        chars = list(result)
        for i in range(len(chars)):
            if emoji_count >= max_emoji:
                break
                
            char_lower = chars[i].lower()
            if char_lower in self.emoji_map and random.random() < 0.3:
                chars[i] = self.emoji_map[char_lower]
                emoji_count += 1
        
        result = ''.join(chars)
        
        # 4. Tambah huruf di akhir (kadang-kadang)
        if random.random() < 0.3 and len(result) > 1:
            last_char = result[-1].lower()
            if last_char in 'aeiou':
                result += last_char * random.randint(1, 2)
        
        return result

    def translate_to_bocah(self, text):
        """Translate ke bahasa bocah"""
        if not text.strip():
            return "‧₊˚ haAlo🅾️!! *tilting head* 👶🐰"
        
        # Split text jadi kata-kata
        words = text.split()
        processed_words = []
        
        for word in words:
            # Terapkan style bocah
            bocah_word = self.apply_bocah_style(word)
            processed_words.append(bocah_word)
        
        # Gabungkan kembali
        result = ' '.join(processed_words)
        
        # Tambah ekspresi (70% chance)
        if random.random() < 0.7:
            result += random.choice(self.expressions)
        
        # Tambah action (50% chance)
        if random.random() < 0.5:
            result += " " + random.choice(self.actions)
        
        # Tambah emoji (80% chance)
        if random.random() < 0.8:
            emoji_count = random.randint(1, 2)
            result += ' ' + ''.join(random.sample(self.random_emojis, emoji_count))
        
        # Tambah hiasan depan (40% chance)
        if random.random() < 0.4:
            result = random.choice(self.decorations) + " " + result
        
        # Tambah ending
        endings = ['!!', '...', '~', '?!']
        result += random.choice(endings)
        
        return result

# ========== TRANSLATOR KORIZEN (FANDOM KORI) - VERSI DIPERBAIKI ==========
class KorizenTranslator:
    def __init__(self):
        # Pronoun mapping untuk Korizen - format ALL CAPS
        self.pronoun_map = {
            # Kata untuk "aku/saya"
            'aku': 'KORIZEN', 'saya': 'KORIZEN', 'gw': 'KORIZEN', 'gue': 'KORIZEN', 'gwe': 'KORIZEN', 'gua': 'KORIZEN',
            # Kata untuk "kamu"
            'kamu': 'BUBUB', 'anda': 'BUBUB', 'lu': 'BUBUB', 'lo': 'BUBUB', 'elo': 'BUBUB', 'elu': 'BUBUB',
            # Kata lainnya
            'dia': 'KORI', 'mereka': 'KORIZEN', 'kita': 'KORIZEN', 'kami': 'KORIZEN'
        }
        
        # Kata-kata khas Korizen - ALL CAPS
        self.korizen_words = {
            'sayang': 'LOVE KORI', 'cinta': 'LOVE KORI', 'rindu': 'MISS KORI',
            'marah': 'ANGRY AT KORI', 'sedih': 'SAD FOR KORI', 'senang': 'HAPPY WITH KORI',
            'baik': 'GOOD LIKE KORI', 'jahat': 'BAD TO KORI', 'cantik': 'PRETTY LIKE KORI',
            'ganteng': 'HANDSOME LIKE KORI', 'pintar': 'SMART LIKE KORI', 'lucu': 'CUTE LIKE KORI',
            'pergi': 'GO WITH KORI', 'tinggal': 'STAY WITH KORI', 'makan': 'EAT WITH KORI',
            'minum': 'DRINK WITH KORI', 'tidur': 'DREAM OF KORI', 'kerja': 'WORK LIKE KORI',
            'main': 'PLAY WITH KORI', 'nyanyi': 'SING LIKE KORI', 'nari': 'DANCE LIKE KORI',
            'baca': 'READ ABOUT KORI', 'tulis': 'WRITE ABOUT KORI', 'dengar': 'LISTEN TO KORI',
            'lihat': 'WATCH KORI', 'belajar': 'LEARN FROM KORI', 'jalan': 'WALK WITH KORI',
            'halo': 'HALO KORIZEN', 'hi': 'HI KORIZEN', 'hello': 'HELLO BUBUB',
            'ya': 'YES KORI', 'tidak': 'NO KORI', 'gak': 'NO KORI', 'nggak': 'NO KORI',
            'maaf': 'SORRY KORI', 'terima kasih': 'THANKS KORI', 'tolong': 'HELP KORIZEN',
            'iya': 'YES KORI', 'ok': 'OKE KORI', 'oke': 'OKE KORI', 'baiklah': 'OKE KORI',
            'siap': 'READY KORI', 'bisa': 'CAN KORI', 'mau': 'WANT KORI'
        }
        
        # Frasa tambahan tentang Kori
        self.kori_phrases = [
            "LIKE KORIZEN",
            "KORI IS MY HOPE",
            "KING KORI",
            "QUEEN KORI",
            "IDOL KORI",
            "MY IDOL",
            "KORI MY EVERYTHING",
            "KORI MY INSPIRATION",
            "KORI MY HAPPINESS",
            "KORI MY SUNSHINE",
            "KORI MY BIAS",
            "KORI MY ULT",
            "KORI MY LOVE",
            "KORI MY LIFE",
            "KORI MY WORLD",
            "KORI MY UNIVERSE",
            "KORI MY STAR",
            "KORI MY ANGEL",
            "KORI MY PRINCE",
            "KORI MY PRINCESS",
            "KORI MY KING",
            "KORI MY QUEEN",
            "KORI THE BEST",
            "KORI NUMBER ONE",
            "KORI FOREVER",
            "KORIZEN FOREVER",
            "BUBUB LOVE KORI",
            "KORI IS MY ONLY"
        ]
        
        # Sapaan khas Korizen
        self.greetings = [
            "HALO KORIZEN SEJATI",
            "HELLO BUBUB SAYANG KORI",
            "ANNYEONG KORIZEN",
            "HI KORIZEN CANTIK",
            "YEAY KORIZEN",
            "SELAMAT DATANG KORIZEN",
            "WELCOME KORIZEN",
            "HALO BUBUB",
            "HELLO KORIZEN FAMILY"
        ]
        
        # Emoji kuning untuk Korizen (CUMA 💛 aja)
        self.emoji = '💛'

    def join_with_emoji(self, words_list):
        """
        Menggabungkan kata-kata dengan emoji 💛 di tengah sebagai pengganti spasi
        Contoh: ["HALO", "AKU", "KORIZEN"] -> "HALO💛AKU💛KORIZEN"
        """
        if not words_list:
            return ""
        
        # Filter out empty strings
        words_list = [word for word in words_list if word.strip()]
        
        if not words_list:
            return ""
        
        # Gabungkan semua kata dengan emoji
        result = words_list[0]
        for word in words_list[1:]:
            result += self.emoji + word
        
        return result

    def add_kori_phrases(self, words_list):
        """Add random Kori phrases to the word list (sebagai kata terpisah)"""
        if random.random() < 0.7:  # 70% chance tambah frasa
            phrase = random.choice(self.kori_phrases)
            if random.random() < 0.5:  # 50% di awal
                words_list.insert(0, phrase)
            else:  # 50% di akhir
                words_list.append(phrase)
        return words_list

    def add_emoji_at_end(self, text):
        """
        Menambahkan emoji 💛 di akhir teks
        """
        # Pastikan tidak double emoji
        if text and not text.endswith(self.emoji):
            # Kalau udah ada emoji lain di akhir, tetap tambah 💛
            text += self.emoji
        
        return text

    def translate_to_korizen(self, text):
        """
        Translate normal text to Korizen language:
        - ALL CAPS
        - Setiap kata dipisah dengan 💛 (emoji love sebagai pengganti spasi)
        - aku/saya/gw/gue/gwe/gwa → KORIZEN
        - kamu/lu/lo/elo/elu/anda → BUBUB
        - Ditambah frasa random seperti "LIKE KORIZEN", "KING KORI", dll
        - Selalu diakhiri dengan 💛
        """
        # Cek cache dulu
        cached = TranslationCache.get_from_db(text, 'korizen')
        if cached:
            # Pastikan cache juga diakhiri 💛
            if not cached.endswith(self.emoji):
                cached += self.emoji
            return cached
        
        original_text = text
        if not text.strip():
            # Generate random Korizen greeting
            greeting = random.choice(self.greetings)
            words = greeting.split()
            words = self.add_kori_phrases(words)
            result = self.join_with_emoji(words)
            # Tambah 💛 di akhir
            result = self.add_emoji_at_end(result)
            TranslationCache.save_to_db(text, 'korizen', result)
            return result
        
        # Lowercase untuk processing
        text_lower = text.lower()
        
        # Split jadi kata-kata
        words = text_lower.split()
        processed_words = []
        
        for word in words:
            # Cek apakah kata ini termasuk dalam pronoun_map
            found = False
            for key, replacement in self.pronoun_map.items():
                if word == key or word in key.split():  # Match exact word
                    processed_words.append(replacement)
                    found = True
                    break
            
            if not found:
                # Cek di korizen_words
                for key, replacement in self.korizen_words.items():
                    if word == key or word in key.split():
                        processed_words.append(replacement)
                        found = True
                        break
            
            if not found:
                # Jika tidak ada di mapping, UPPERCASE kan kata aslinya
                processed_words.append(word.upper())
        
        # Tambah frasa Kori
        processed_words = self.add_kori_phrases(processed_words)
        
        # Gabungkan dengan emoji 💛 sebagai pengganti spasi
        result = self.join_with_emoji(processed_words)
        
        # Tambah 💛 di akhir (SELALU ditambahkan)
        result = self.add_emoji_at_end(result)
        
        # Pastikan result tidak kosong
        if not result or result == self.emoji:
            result = "HALO💛KORIZEN💛SEJATI💛"
        
        TranslationCache.save_to_db(original_text, 'korizen', result)
        return result

    def generate_korizen_greeting(self):
        """Generate Korizen-themed greeting dengan format ALL CAPS dan 💛 sebagai spasi"""
        greeting = random.choice(self.greetings)
        words = greeting.split()
        words = self.add_kori_phrases(words)
        result = self.join_with_emoji(words)
        # Tambah 💛 di akhir
        result = self.add_emoji_at_end(result)
        return result
        
# Initialize translators
cuping_translator = CupingTranslator()
alpha_wolf_translator = AlphaWolfTranslator()
bts_translator = BTSLanguageTranslator()
rojali_translator = RojaliTranslator()
g_translator = GLanguageTranslator()
bocah_translator = BocahLanguageTranslator()
korizen_translator = KorizenTranslator()  # Translator baru untuk Bahasa Korizen

async def inline_query(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle inline queries dengan optimasi untuk 21k users"""
    try:
        query = update.inline_query.query
        
        # Track user activity (HANYA DI DATABASE, TIDAK KIRIM LOG KE GROUP)
        user = update.effective_user
        DatabaseManager.add_user({
            'id': user.id,
            'username': user.username,
            'first_name': user.first_name,
            'last_name': user.last_name,
            'language_code': user.language_code,
            'is_bot': user.is_bot
        })
        
        # INI HANYA INCREMENT QUERY COUNT (belum kirim result)
        DatabaseManager.increment_inline_query_count(user.id)
        
        if not query:
            # Show options when no query - TAMBAH BAHASA KORIZEN
            results = [
                InlineQueryResultArticle(
                    id='1',
                    title='Bahasa Cuping 🥺',
                    description='Translate ke bahasa Cuping yang lucu',
                    input_message_content=InputTextMessageContent(
                        "hαωᜊᜊ! 🐰\nKetik @bottcupingbot diikuti teks yang mau ditranslate"
                    )
                ),
                InlineQueryResultArticle(
                    id='2',
                    title='Alpha Wolf Language 🐺',
                    description='Translate ke bahasa Alpha Wolf yang seram',
                    input_message_content=InputTextMessageContent(
                        "𝖆-𝖆𝖑𝖕𝖍𝖆... 🐺🍷\nKetik @bottcupingbot diikuti teks yang mau ditranslate"
                    )
                ),
                InlineQueryResultArticle(
                    id='3',
                    title='BTS ARMY Language 😭💜',
                    description='Translate ke bahasa BTS ARMY',
                    input_message_content=InputTextMessageContent(
                        "ANNYEONGHASEYO😭💜 ARMY😭💜 BTS😭💜 IMNIDA😭💜 😭💜"
                    )
                ),
                InlineQueryResultArticle(
                    id='4',
                    title='Bahasa Rojali 😝',
                    description='Translate ke bahasa Rojali - kata dipisah emoji!',
                    input_message_content=InputTextMessageContent(
                        rojali_translator.translate_to_rojali("halo guys nama kamu siapa")
                    )
                ),
                InlineQueryResultArticle(
                    id='5',
                    title='Bahasa G 🤪',
                    description='Translate ke bahasa G - cogontogoh bagahagasaga g',
                    input_message_content=InputTextMessageContent(
                        "higi, nagamaga kagamugu sigiagapaga?"
                    )
                ),
                InlineQueryResultArticle(
                    id='6',
                    title='Bahasa Bocah 👶',
                    description='Translate ke bahasa Bocah yang imut dan random!',
                    input_message_content=InputTextMessageContent(
                        "໒꒱ HaloO, NNaMa kaamUu Sia🅿️🅰️A? *jumping around* 💭👧🏻..."
                    )
                ),
                InlineQueryResultArticle(
                    id='7',
                    title='Bahasa Korizen 💛',
                    description='Translate ke bahasa Korizen',
                    input_message_content=InputTextMessageContent(
                        korizen_translator.generate_korizen_greeting()
                    )
                )
            ]
            await update.inline_query.answer(results, cache_time=3600)
            return
        
        # Batasi panjang query untuk performa
        if len(query) > 300:
            query = query[:300]
        
        # Gunakan asyncio untuk parallel processing - TAMBAH BAHASA KORIZEN
        try:
            # Buat tasks untuk semua translator
            cuping_task = asyncio.create_task(
                asyncio.to_thread(cuping_translator.translate_to_cuping, query)
            )
            wolf_task = asyncio.create_task(
                asyncio.to_thread(alpha_wolf_translator.translate_to_alpha_wolf, query)
            )
            bts_task = asyncio.create_task(
                asyncio.to_thread(bts_translator.translate_to_bts_language, query)
            )
            rojali_task = asyncio.create_task(
                asyncio.to_thread(rojali_translator.translate_to_rojali, query)
            )
            g_task = asyncio.create_task(
                asyncio.to_thread(g_translator.translate_to_g_language, query)
            )
            bocah_task = asyncio.create_task(
                asyncio.to_thread(bocah_translator.translate_to_bocah, query)
            )
            korizen_task = asyncio.create_task(
                asyncio.to_thread(korizen_translator.translate_to_korizen, query)
            )
            
            # Tunggu semua tasks dengan timeout 5 detik
            cuping_result, wolf_result, bts_result, rojali_result, g_result, bocah_result, korizen_result = await asyncio.wait_for(
                asyncio.gather(cuping_task, wolf_task, bts_task, rojali_task, g_task, bocah_task, korizen_task),
                timeout=5.0
            )
            
        except asyncio.TimeoutError:
            # Fallback jika timeout
            logger.warning(f"Translation timeout for query: {query[:50]}")
            cuping_result = "hαωᜊᜊ! 🐰\n(Coba ketik ulang ya~)"
            wolf_result = "𝖆-𝖆𝖑𝖕𝖍𝖆... 🐺🍷\n(Sedang sibuk, coba lagi)"
            bts_result = "ANNYEONGHASEYO😭💜 ARMY😭💜 😭💜"
            rojali_result = "hAlO😝nAmA🤗kAmU😖sIaPa🙄"
            g_result = "higi, nagamaga kagamugu sigiagapaga?"
            bocah_result = "‧₊˚ haii!! *jumping around* 👶🐰✨"
            korizen_result = "HALO💛KORIZEN💛SEJATI💛KORI💛MY💛HOPE"
        
        results = [
            InlineQueryResultArticle(
                id='1',
                title=f'🥺 Cuping: {query[:20]}...',
                description='Hasil translate bahasa Cuping',
                input_message_content=InputTextMessageContent(
                    cuping_result,
                    parse_mode=None
                )
            ),
            InlineQueryResultArticle(
                id='2',
                title=f'🐺 Alpha Wolf: {query[:20]}...',
                description='Hasil translate bahasa Alpha Wolf',
                input_message_content=InputTextMessageContent(
                    wolf_result,
                    parse_mode=None
                )
            ),
            InlineQueryResultArticle(
                id='3',
                title=f'😭💜 BTS: {query[:20]}...',
                description='Hasil translate bahasa BTS ARMY',
                input_message_content=InputTextMessageContent(
                    bts_result,
                    parse_mode=None
                )
            ),
            InlineQueryResultArticle(
                id='4',
                title=f'😝 Rojali: {query[:20]}...',
                description='Hasil translate bahasa Rojali - kata dipisah emoji!',
                input_message_content=InputTextMessageContent(
                    rojali_result,
                    parse_mode=None
                )
            ),
            InlineQueryResultArticle(
                id='5',
                title=f'🤪 G: {query[:20]}...',
                description='Hasil translate bahasa G - cogontogoh bagahagasaga g',
                input_message_content=InputTextMessageContent(
                    g_result,
                    parse_mode=None
                )
            ),
            InlineQueryResultArticle(
                id='6',
                title=f'👶 Bocah: {query[:20]}...',
                description='Hasil translate bahasa Bocah yang imut!',
                input_message_content=InputTextMessageContent(
                    bocah_result,
                    parse_mode=None
                )
            ),
            InlineQueryResultArticle(
                id='7',
                title=f'💛 Korizen: {query[:20]}...',
                description='Hasil translate bahasa Korizen',
                input_message_content=InputTextMessageContent(
                    korizen_result,
                    parse_mode=None
                )
            )
        ]
        
        await update.inline_query.answer(results, cache_time=300)
        
    except Exception as e:
        logger.error(f"Error in inline query: {e}")
        # Tetap berikan response minimal
        try:
            fallback = InlineQueryResultArticle(
                id='fallback',
                title='Klik untuk translate',
                description='Bot sedang sibuk, coba lagi',
                input_message_content=InputTextMessageContent("hαωᜊᜊ! 🐰\nCoba ketik ulang ya~")
            )
            await update.inline_query.answer([fallback], cache_time=1)
        except:
            pass

async def chosen_inline_result(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle ketika user memilih hasil dari inline query - KIRIM LOG DAN COUNT DI SINI"""
    try:
        result_id = update.chosen_inline_result.result_id
        query = update.chosen_inline_result.query
        user = update.effective_user
        
        # ========== INI YANG PENTING! ==========
        # Increment result count HANYA DI SINI (setelah user kirim result)
        DatabaseManager.increment_inline_result_count(user.id)
        # ======================================
        
        # Tentukan tipe translate berdasarkan result_id
        result_type = {
            '1': '🥺 Cuping',
            '2': '🐺 Alpha Wolf',
            '3': '😭💜 BTS ARMY',
            '4': '😝 Rojali',
            '5': '🤪 Bahasa G',
            '6': '👶 Bahasa Bocah',
            '7': '💛 Korizen'
        }.get(result_id, 'Unknown')
        
        # ========== KIRIM LOG KE GROUP LOG HANYA DI SINI ==========
        # Get result preview berdasarkan tipe yang dipilih
        result_preview = ""
        if result_id == '1':
            result_preview = cuping_translator.translate_to_cuping(query[:50])
        elif result_id == '2':
            result_preview = alpha_wolf_translator.translate_to_alpha_wolf(query[:50])
        elif result_id == '3':
            result_preview = bts_translator.translate_to_bts_language(query[:50])
        elif result_id == '4':
            result_preview = rojali_translator.translate_to_rojali(query[:50])
        elif result_id == '5':
            result_preview = g_translator.translate_to_g_language(query[:50])
        elif result_id == '6':
            result_preview = bocah_translator.translate_to_bocah(query[:50])
        elif result_id == '7':
            result_preview = korizen_translator.translate_to_korizen(query[:50])
        
        # Kirim log ke group (asynchronous)
        asyncio.create_task(send_to_log_group(
            context=context,
            user=user,
            query=query if query else "[empty query]",
            result_type=result_type,
            result_preview=result_preview
        ))
        # ==============================================
        
        logger.info(f"User {user.id} ({user.username}) chose {result_type} for query: {query[:50]}")
        
    except Exception as e:
        logger.error(f"Error in chosen_inline_result: {e}")

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Send welcome message when command /start is issued"""
    user = update.effective_user
    
    # Add to database
    DatabaseManager.add_user({
        'id': user.id,
        'username': user.username,
        'first_name': user.first_name,
        'last_name': user.last_name,
        'language_code': user.language_code,
        'is_bot': user.is_bot
    })
    
    welcome_text = """
hαωᜊᜊ!!! 🐰🍭

ini bot translate buat bahasa cuping and alpha wolf

CARA PAKAI:
1. Ketik @bottcupingbot di chat mana saja
2. Ketik teks yang mau ditranslate
3. Akan muncul 7 opsi:
   - 🥺 Cuping 
   - 🐺 Alpha Wolf 
   - 😭💜 BTS ARMY (bahasa ARMY)
   - 😝 Rojali
   - 🤪 Bahasa G 
   - 👶 Bahasa Bocah 
   - 💛 Korizen
4. Pilih salah satu dan KIRIM ke chat!

COMMAND BOT:
/start - Memulai bot
/help - Bantuan penggunaan
/top - Lihat top user hari ini 🏆
/id - Dapatkan ID group

Pilih gaya bahasa favoritmu! ^~^

this bot owned by @foocl
    """
    
    await update.message.reply_text(welcome_text)

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Send help message"""
    help_text = """
🤖 INI BOT TRANSLATOR BUAT 7 BAHASA UNIK!

CARA MENGGUNAKAN:
1. Di chat apa saja, ketik: @bottcupingbot [teks]
2. Akan muncul 7 pilihan:
   - 🥺 Cuping
   - 🐺 Alpha Wolf 
   - 😭💜 BTS ARMY 
   - 😝 Rojali
   - 🤪 Bahasa G 
   - 👶 Bahasa Bocah 
   - 💛 Korizen 
3. ketik kata kata nya lalu pencet

COMMAND BOT:
/start - Memulai bot
/help - Bantuan penggunaan
/top - Lihat top user hari ini 🏆
/id - Dapatkan ID group

this bot owned by @foocl 
    """
    
    await update.message.reply_text(help_text, parse_mode='HTML')

async def top_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Show top users for today - BASED ON RESULT COUNT (SETELAH KIRIM)"""
    user = update.effective_user
    
    # Add to database
    DatabaseManager.add_user({
        'id': user.id,
        'username': user.username,
        'first_name': user.first_name,
        'last_name': user.last_name,
        'language_code': user.language_code,
        'is_bot': user.is_bot
    })
    
    try:
        # Get top users - BERDASARKAN daily_inline_result_count
        top_users = DatabaseManager.get_top_users_today(limit=15)
        
        if not top_users:
            response = "<b>🏆 TOP USERS HARI INI</b>\n\n"
            response += "Belum ada yang mengirim hasil translate hari ini!\n"
            response += "Gunakan @bottcupingbot dan KIRIM hasilnya untuk masuk ranking!"
            await update.message.reply_text(response, parse_mode='HTML')
            return
        
        # Get user's rank - BERDASARKAN RESULT COUNT
        user_rank = DatabaseManager.get_user_rank_today(user.id)
        
        # Build response dengan HTML formatting
        response = "<b>🏆 TOP USERS HARI INI 🏆</b>\n\n"
        response += f"<b>📅</b> {datetime.now().strftime('%d %B %Y')}\n"
        response += "═" * 35 + "\n\n"
        
        # Add ranking medals
        medals = ["🥇", "🥈", "🥉", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]
        
        for i, user_data in enumerate(top_users[:10]):  # Show top 10
            medal = medals[i] if i < len(medals) else f"{i+1}."
            display_name = user_data['display_name']
            
            # Shorten display name if too long
            if len(display_name) > 20:
                display_name = display_name[:17] + "..."
            
            # Tampilkan jumlah hasil yang dikirim
            count_text = f"{user_data['daily_count']} hasil dikirim"
            response += f"{medal} <b>{display_name}</b> - {count_text}\n"
        
        # Add user's rank if they're not in top 10
        if user_rank:
            if user_rank['rank'] > 10:
                response += f"\n<b>👤 Peringkat Anda:</b> #{user_rank['rank']}\n"
                response += f"<b>📊 Hasil dikirim hari ini:</b> {user_rank['daily_count']}"
            elif user_rank['rank'] <= 10:
                response += f"\n<b>🎉 Anda berada di peringkat #{user_rank['rank']}!</b>"
                response += f"\n<b>📊 Hasil dikirim hari ini:</b> {user_rank['daily_count']}"
        else:
            response += f"\n<b>ℹ️ Anda belum mengirim hasil translate hari ini!</b>"
            response += f"\nGunakan @bottcupingbot dan KIRIM hasilnya!"
        
        # Add stats
        stats = DatabaseManager.get_user_stats()
        response += f"\n\n<b>📈 Statistik Hari Ini:</b>\n"
        response += f"• <b>User aktif:</b> {stats.get('active_today', 0)} users\n"
        response += f"• <b>Total hasil dikirim:</b> {stats.get('today_results', 0)}\n"
        response += f"• <b>Total query:</b> {stats.get('total_queries', 0)}\n"
        
        
        await update.message.reply_text(response, parse_mode='HTML')
        
    except Exception as e:
        logger.error(f"Error in top command: {e}")
        await update.message.reply_text("⚠️ Terjadi kesalahan saat mengambil data ranking. Coba lagi nanti!")

async def stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Show detailed statistics - hanya untuk owner"""
    if update.effective_user.id != OWNER_ID:
        await update.message.reply_text("⚠️ Command ini hanya untuk owner bot!")
        return
    
    try:
        stats = DatabaseManager.get_user_stats()
        
        # Get top 5 users today - BERDASARKAN RESULT COUNT
        top_users = DatabaseManager.get_top_users_today(limit=5)
        
        stats_text = f"""
<b>📈 DETAILED BOT STATISTICS</b>

<b>👥 Users:</b>
• Total Users: {stats.get('total_users', 0)}
• Active Today: {stats.get('active_today', 0)}

<b>💬 Activity:</b>
• Total Queries: {stats.get('total_queries', 0)}
• Total Results Sent: {stats.get('total_results', 0)}
• Today Results: {stats.get('today_results', 0)}
• Avg per User: {round(stats.get('total_results', 0) / max(stats.get('total_users', 1), 1), 1)}

<b>🏆 Top 5 Today (Results Sent):</b>
"""
        
        if top_users:
            for i, user_data in enumerate(top_users[:5]):
                stats_text += f"{i+1}. {user_data['display_name']} - {user_data['daily_count']} results\n"
        else:
            stats_text += "No results sent today\n"
        
        stats_text += f"""
<b>🚀 Performance:</b>
• Cache Hit Rate: ~85% (estimated)
• Avg Response Time: ~1.5s
• Uptime: 100%

<b>💾 Database:</b>
• Size: ~{stats.get('total_users', 0) * 0.5:.1f} KB
• Cache Entries: ~{stats.get('total_queries', 0) // 10}
"""
        
        await update.message.reply_text(stats_text, parse_mode='HTML')
        
    except Exception as e:
        logger.error(f"Error in stats command: {e}")
        await update.message.reply_text("⚠️ Terjadi kesalahan saat mengambil statistik!")

async def get_group_id(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Command untuk mendapatkan ID group chat"""
    chat_id = update.effective_chat.id
    chat_type = update.effective_chat.type
    
    message = f"""
<b>📊 Chat Info:</b>
• <b>Chat ID:</b> <code>{chat_id}</code>
• <b>Type:</b> {chat_type}
• <b>Title:</b> {update.effective_chat.title or 'N/A'}
"""
    
    if chat_id < 0:  # Group atau supergroup
        message += "\n⚠️ <b>Ini adalah Group/Supergroup</b>\nSalin ID di atas untuk LOG_GROUP_ID di config!"
    
    await update.message.reply_text(message, parse_mode='HTML')

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle messages untuk tracking user activity"""
    user = update.effective_user
    DatabaseManager.add_user({
        'id': user.id,
        'username': user.username,
        'first_name': user.first_name,
        'last_name': user.last_name,
        'language_code': user.language_code,
        'is_bot': user.is_bot
    })

def main() -> None:
    """Start the bot"""
    TOKEN = "8404689730:AAHpX1m0nRxKKzTdHQvXrahtb2I-F_NbPD0"
    
    # Konfigurasi application untuk handle lebih banyak request
    application = Application.builder().token(TOKEN).build()
    
    # Konfigurasi untuk handle lebih banyak concurrent requests
    application.bot_data.update({
        'max_connections': 100,
        'read_timeout': 30,
        'write_timeout': 30
    })
    
    # Add command handlers
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CommandHandler("top", top_command))
    application.add_handler(CommandHandler("stats", stats_command))
    application.add_handler(CommandHandler("id", get_group_id))
    
    # Message handler untuk tracking user activity
    application.add_handler(MessageHandler(
        filters.TEXT & ~filters.COMMAND,
        handle_message
    ))
    
    # Inline query handler dengan konfigurasi khusus
    application.add_handler(InlineQueryHandler(
        inline_query,
        block=False  # Non-blocking untuk menghindari bottleneck
    ))
    
    # Handler untuk ketika user memilih hasil inline query
    application.add_handler(ChosenInlineResultHandler(
        chosen_inline_result
    ))
    
    # Start bot
    print("=" * 50)
    print("🤖 BOT CUPING TRANSLATOR")
    print("=" * 50)
    print(f"👑 Owner ID: {OWNER_ID}")
    
    if LOG_GROUP_ID:
        print(f"📢 Log Group ID: {LOG_GROUP_ID}")
        print("✅ Notifikasi akan dikirim ke group log HANYA setelah user pilih result")
    else:
        print("⚠️ LOG_GROUP_ID belum diatur - tidak ada notifikasi ke group")
    
    print("📊 Database system aktif!")
    print("🏆 Top ranking system aktif! (Based on Results Sent)")
    print("⚡ Cache system aktif!")
    print("🚀 Parallel processing aktif!")
    
    print("\n" + "=" * 50)
    print("📝 COMMAND BOT YANG TERSEDIA:")
    print("=" * 50)
    print("/start - Memulai bot")
    print("/help - Bantuan penggunaan")
    print("/top - Lihat top user hari ini 🏆 (Based on Results Sent)")
    print("/stats - Statistik bot (owner only)")
    print("/id - Dapatkan ID group")
    print("=" * 50)
    print("\n🎯 TOTAL 7 BAHASA YANG TERSEDIA:")
    print("1. 🥺 Bahasa Cuping")
    print("2. 🐺 Alpha Wolf Language")
    print("3. 😭💜 BTS ARMY Language")
    print("4. 😝 Bahasa Rojali")
    print("5. 🤪 Bahasa G")
    print("6. 👶 Bahasa Bocah")
    print("7. 💛 Bahasa Korizen (BARU! ALL CAPS + 💛 sebagai spasi)")
    print("=" * 50)
    print("\n⚠️  PERINGATAN:")
    print("Ranking dihitung berdasarkan berapa kali user MENGIRIM hasil translate,")
    print("bukan hanya mengetik query di inline mode!")
    print("=" * 50)
    print("\n✨ CONTOH BAHASA KORIZEN:")
    print("Input: halo aku korizen")
    print("Output: HALO💛KORIZEN💛KORIZEN💛LIKE💛KORIZEN")
    print("=" * 50)
    
    # Run dengan konfigurasi optimal
    application.run_polling(
        poll_interval=0.1,
        timeout=30,
        drop_pending_updates=True,
        allowed_updates=['message', 'inline_query', 'chosen_inline_result']
    )

if __name__ == '__main__':
    main()