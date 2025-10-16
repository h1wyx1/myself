import os
import json
import time
import random
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.common.exceptions import NoSuchElementException, WebDriverException, TimeoutException
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
import sys
import re
import socks
import socket



BASE_URL = "https://www.subito.it/annunci-italia/vendita/usato/?o={}"
NUM_PAGES = int(os.environ.get("NUM_PAGES", "1"))
MESSAGE_TEXT = os.environ.get("MESSAGE_TEXT", "")
GREETING = os.getenv("GREETING_TEXT", "")
WAIT_TIME = 1.4
EXCLUDE_KEYWORDS = ("auto", "moto")
# ------------------- Cookies и Proxy -------------------
COOKIES_FILE = os.environ.get("COOKIES_FILE", "cookies.txt")
PROXY = os.environ.get("PROXY", "proxy.txt")  # формат: host:port или user:pass@host:port
DELAY = float(os.getenv("MESSAGE_DELAY", 0))

def parse_cookie_line(line):
    parts = [p.strip() for p in line.split(';') if p.strip()]
    if not parts:
        return None
    name_value = parts[0]
    if '=' not in name_value:
        return None
    name, value = name_value.split('=', 1)
    cookie = {"name": name.strip(), "value": value.strip()}
    for attr in parts[1:]:
        if '=' in attr:
            k, v = attr.split('=', 1)
            k = k.strip().lower()
            v = v.strip()
            if k == 'domain':
                cookie['domain'] = v
            elif k == 'path':
                cookie['path'] = v
            elif k in ('expiry', 'expires'):
                try:
                    cookie['expiry'] = int(v)
                except:
                    pass
        else:
            k = attr.strip().lower()
            if k in ('secure',):
                cookie['secure'] = True
            if k in ('httponly',):
                cookie['httpOnly'] = True
    return cookie

def load_cookies_from_txt_file(path):
    cookies = []
    try:
        with open(path, 'r', encoding='utf-8') as f:
            raw = f.read().strip()
            if not raw:
                return cookies
            try:
                data = json.loads(raw)
                if isinstance(data, dict):
                    cookies = [data]
                elif isinstance(data, list):
                    cookies = data
            except json.JSONDecodeError:
                for line in raw.splitlines():
                    c = parse_cookie_line(line.strip())
                    if c:
                        cookies.append(c)
    except FileNotFoundError:
        print(f"Файл {path} не найден.")
    return cookies

def create_driver():
    match = re.match(r'([^:]+):([^@]+)@([^:]+):(\d+)', PROXY)
    if match:
        user = match.group(1)
        password = match.group(2)
        host = match.group(3)
        port = int(match.group(4))

    options = webdriver.ChromeOptions()
    options.add_argument("--start-maximized")
    options.add_argument("--disable-gpu")
    options.add_argument("--window-size=1920,1080")
    options.add_argument("--start-maximized")
    options.add_argument("--blink-settings=imagesEnabled=false")
    options.add_argument("--disable-infobars")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--no-sandbox")
    options.add_experimental_option('excludeSwitches', ['enable-logging'])
    options.add_argument("--log-level=3") 
    options.add_argument("--silent")
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_argument("--enable-unsafe-swiftshader")
    options.add_argument("user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.7390.66 Safari/537.36")
    return webdriver.Chrome(options=options)

def inject_cookies(driver, cookies):
    driver.get("https://www.subito.it/")
    time.sleep(2)
    added = 0
    for c in cookies:
        try:
            cookie = dict(c)
            domain = cookie.get("domain", ".subito.it")
            if "subito.it" not in domain:
                continue
            cookie['domain'] = ".subito.it"
            for k in list(cookie.keys()):
                if cookie[k] is None:
                    del cookie[k]
            driver.add_cookie(cookie)
            added += 1
        except Exception as e:
            print(f"❌ Не удалось добавить cookie {cookie.get('name')}: {e}")
            continue

    if added:
        try:
            driver.refresh()
            time.sleep(1)
            print(f"✅ Добавлено {added} cookie")
        except Exception as e:
            print(f"⚠️ Ошибка при обновлении страницы после добавления cookie: {e}")

def parse_price(text):
    if not text:
        return 0
    t = text.replace("€","").replace("\u00A0","").replace(".","").replace(",","").replace(" ","")
    try:
        return int(t)
    except ValueError:
        return 0

def parse_ads_on_page(driver):
    driver.get(BASE_URL.format(random.randint(1, 300)))
    WebDriverWait(driver, 15).until(EC.presence_of_all_elements_located((By.CSS_SELECTOR, "div.SmallCard-module_card__3hfzu")))
    ads = driver.find_elements(By.CSS_SELECTOR, "div.SmallCard-module_card__3hfzu")
    filtered = []
    for ad in ads:
        try:
            link = ad.find_element(By.CSS_SELECTOR, "a.SmallCard-module_link__hOkzY").get_attribute("href")
            price_text = ad.find_element(By.CSS_SELECTOR, ".index-module_price__N7M2x").text
            price_value = parse_price(price_text)
            if contains_excluded_keyword(link):
                continue
            if 0 < price_value <= 1000:
                filtered.append(link)
        except Exception as e:
            print(f"{e}")
    print(filtered)
    return filtered

def contains_excluded_keyword(text):
    t = text.lower()
    for kw in EXCLUDE_KEYWORDS:
        if kw in t:
            return True
    return False

def contact_seller(driver, ad_link, counter):
    wait = WebDriverWait(driver, 4)
    driver.execute_script("window.open(arguments[0]);", ad_link)
    driver.switch_to.window(driver.window_handles[-1])
    try:
        contact_button = wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "button.PrivateUserProfileBadge_contactButton__0gmmU")))
        driver.execute_script("arguments[0].scrollIntoView()", contact_button)
        contact_button = wait.until(EC.element_to_be_clickable((By.CSS_SELECTOR, "button.PrivateUserProfileBadge_contactButton__0gmmU")))
        contact_button.click()
    except Exception as e:
        pass
    try:
        contact_button = wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "button.AdReplyButtons_contactButton__m79Sm")))
        driver.execute_script("arguments[0].scrollIntoView()", contact_button)
        contact_button = wait.until(EC.element_to_be_clickable((By.CSS_SELECTOR, "button.AdReplyButtons_contactButton__m79Sm")))
        contact_button.click()
    except Exception as e:
        pass
    try:
        message_box = wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "textarea#body")))
        driver.execute_script("arguments[0].scrollIntoView()", message_box)
        message_box = wait.until(EC.element_to_be_clickable((By.CSS_SELECTOR, "textarea#body")))
        message_box.click()
        message_box.clear()
        message_box.send_keys(GREETING)
        send_button = wait.until(EC.element_to_be_clickable((By.CSS_SELECTOR,"button.form_submitButton__5dbFc[type='submit']")))
        send_button.click()
        time.sleep(2)
        error_elements = driver.find_elements(By.XPATH, "//*[contains(text(), \"C'è stato un errore e non è stato possibile inviare il tuo messaggio. Ti invitiamo a riprovare.\")]")
        if error_elements:
            print("❌ Аккаунт заблокирован: отправка сообщений невозможна. Софт остановлен полностью. Обновите аккаунт!", flush=True)
            sys.exit()
    except TimeoutException:
        print(f"#{counter} Пасты не были отправлены: {ad_link}", flush=True)
        return False
    try:
        driver.get("https://areariservata.subito.it/messaggi?from=dropdown")
        time.sleep(10)
        messages = WebDriverWait(driver, 15).until(EC.presence_of_all_elements_located((By.CSS_SELECTOR, "li[data-testid^='conversations-list-item-scroller']")))
        
        for message in messages:
            message_preview = message.find_element(By.CSS_SELECTOR, ".msg-list__message span").text
            if GREETING.lower() in message_preview.lower():
                open_button = driver.find_element(By.CSS_SELECTOR, 'li[data-testid="conversations-list-item-scroller-1"]')
                open_button.click()
                message_box = wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "textarea#messaging-widget-textarea")))
                message_box.click()
                message_box.clear()
                message_box.send_keys(MESSAGE_TEXT)
                message_box.send_keys(Keys.ENTER)
                print(f"#{counter} Пасты отправлены: {ad_link}", flush=True)
                time.sleep(DELAY)
                break
    except Exception:
        print(f"#{counter} Пасты не были отправлены: {ad_link}", flush=True)
    
    finally:
        driver.close()
        driver.switch_to.window(driver.window_handles[0])

def main():
    driver = create_driver()
    cookies = load_cookies_from_txt_file(COOKIES_FILE)
    if cookies:
        inject_cookies(driver, cookies)
    print("РАССЫЛКА СТАРТОВАЛА")
    counter = 0
    count = 0
    all_ads = []
    for page in range(1, 15):
        while count < NUM_PAGES:
            try:
                ads = parse_ads_on_page(driver)
                all_ads.extend(ads)
                count += len(ads)
            except Exception as e:
                print(f"Ошибка при парсинге страницы {page}: {e}")

    for ad_link in all_ads:
        counter += 1
        print(f"Контакт: {ad_link}")
        contact_seller(driver, ad_link, counter)

    driver.quit()
    print("Готово. Рассылка завершена.")

if __name__ == "__main__":
    main()
