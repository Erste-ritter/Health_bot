from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import Message, BotCommand, BotCommandScopeDefault, ReplyKeyboardMarkup,KeyboardButton, InlineKeyboardMarkup, InlineKeyboardButton, BotCommandScopeDefault
from aiogram.filters import CommandStart, Command
from aiogram import BaseMiddleware
from aiogram.types.base import TelegramObject
from aiogram.filters import StateFilter
from aiogram.types import CallbackQuery
import logging
import csv
import asyncio
import nest_asyncio
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_gigachat.chat_models import GigaChat
import datetime
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
import requests
import uuid
import time

# Настройка логирования
logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

# Инициализация планировщика
scheduler = AsyncIOScheduler()

# Конфигурация бота
BOT_TOKEN = "7736030541:AAGY5UZIxE3cBuK6vp02Eh2Yg8N8TnfRLv0"
GigaChatKey = "NGM2ZDJiZmUtYTQ0MS00YjgzLThiNmQtYWM0M2E2ZmU0YWE5OjMzODc1ZmRhLTM2MTgtNGJiOC1hNGFjLTA3MDhjMGEyYzZjOA=="

bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher(storage=MemoryStorage())

# Файл для хранения данных пользователей
USER_DATA_FILE = "user_data.csv"


# Состояния для машины состояний
class RegistrationForm(StatesGroup):
    name = State()
    age = State()
    email = State()
    weight = State()
    goal = State()


class EditForm(StatesGroup):
    name = State()
    age = State()
    email = State()
    weight = State()
    goal = State()


class GigaChatDialog(StatesGroup):
    active = State()


# Проверка регистрации пользователя
def is_user_registered(user_id):
    try:
        with open(USER_DATA_FILE, mode='r', newline='', encoding='utf-8') as file:
            reader = csv.DictReader(file)
            for row in reader:
                try:
                    if int(row['user_id']) == user_id:
                        return True
                except ValueError:
                    continue
    except FileNotFoundError:
        return False
    return False


# Вычисление дневной нормы воды
def calculate_daily_water(weight):
    try:
        weight = int(weight)
        if weight < 30 or weight > 300:
            raise ValueError("Вес вне допустимого диапазона.")
        return weight * 30
    except ValueError as e:
        logging.error(f"Ошибка в весе: {e}")
        return 0


# Функция для загрузки данных пользователя
def load_user_data(user_id):
    try:
        with open(USER_DATA_FILE, mode='r', newline='', encoding='utf-8') as file:
            reader = csv.DictReader(file)
            for row in reader:
                if int(row['user_id']) == user_id:
                    return row
    except FileNotFoundError:
        logging.error("Файл с данными пользователей не найден.")
    except Exception as e:
        logging.error(f"Ошибка загрузки данных пользователя: {e}")
    return None


# Сохранение данных пользователя
def save_user_data(user_id, name, age, email, weight, goal, current_water=0, daily_water_target=0,
                   training_notifications="выкл"):
    daily_water_target = calculate_daily_water(weight)
    try:
        file_exists = False
        try:
            with open(USER_DATA_FILE, mode='r', encoding='utf-8') as file:
                file_exists = True
        except FileNotFoundError:
            pass

        with open(USER_DATA_FILE, mode='a', newline='', encoding='utf-8') as file:
            writer = csv.DictWriter(file,
                                    fieldnames=['user_id', 'name', 'age', 'email', 'weight', 'goal', 'current_water',
                                                'daily_water_target', 'training_notifications'])
            if not file_exists:
                writer.writeheader()
            writer.writerow({
                'user_id': user_id,
                'name': name,
                'age': age,
                'email': email,
                'weight': weight,
                'goal': goal,
                'current_water': current_water,
                'daily_water_target': daily_water_target,
                'training_notifications': training_notifications
            })
    except Exception as e:
        logging.error(f"Ошибка сохранения данных: {e}")


# Обновление данных пользователя
def update_user_data(user_id, field, value):
    rows = []
    updated = False
    try:
        with open(USER_DATA_FILE, mode="r", encoding="utf-8") as file:
            reader = csv.DictReader(file)
            rows = list(reader)

        for row in rows:
            if int(row["user_id"]) == user_id:
                if field == "training_notifications":
                    row[field] = value
                elif field == "current_water":
                    current_value = int(row.get(field, 0)) + value
                    current_value = max(0, current_value)
                    row[field] = str(current_value)
                else:
                    row[field] = value
                if field == "weight":
                    row["daily_water_target"] = calculate_daily_water(value)
                updated = True

        if not updated:
            logging.error(f"Пользователь с ID {user_id} не найден.")
            return False

        with open(USER_DATA_FILE, mode="w", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=rows[0].keys())
            writer.writeheader()
            writer.writerows(rows)

        updated_row = next(row for row in rows if int(row["user_id"]) == user_id)
        return int(updated_row.get("current_water", 0)), int(updated_row.get("daily_water_target", 0)), updated_row.get(
            "training_notifications", "выкл")
    except FileNotFoundError:
        logging.error("Файл с данными пользователей не найден.")
        return False
    except Exception as e:
        logging.error(f"Ошибка обновления данных: {e}")
        return False


# Middleware для проверки регистрации
class RegistrationMiddleware(BaseMiddleware):
    async def __call__(self, handler, event: TelegramObject, data: dict):
        if isinstance(event, Message):
            user_id = event.from_user.id
            state = data["state"]
            current_state = await state.get_state()
            if current_state in [RegistrationForm.name.state, RegistrationForm.age.state, RegistrationForm.email.state,
                                 RegistrationForm.weight.state, RegistrationForm.goal.state]:
                await handler(event, data)
                return
            if not is_user_registered(user_id) and event.text not in ["/start", "/register"]:
                await event.answer("Вы не зарегистрированы. Пожалуйста, используйте команду /register для начала.")
                return
        await handler(event, data)


# Меню команд
def main_menu():
    buttons = [
        [KeyboardButton(text="📖📖 Начать"), KeyboardButton(text="📝📝 Регистрация")],
        [KeyboardButton(text="👤👤 Просмотр профиля"), KeyboardButton(text="🤖 Общение с ИИ")],
        [KeyboardButton(text="🌢🌢 Вода"), KeyboardButton(text="🔔🔔 Управление уведомлениями")],
        [KeyboardButton(text="🖍🖍 Редактировать данные")]
    ]
    return ReplyKeyboardMarkup(keyboard=buttons, resize_keyboard=True)


def advice_menu():
    buttons = [
        [KeyboardButton(text="Совет"), KeyboardButton(text="Завершить")],
    ]
    return ReplyKeyboardMarkup(keyboard=buttons, resize_keyboard=True)


def water_menu():
    buttons = [
        [KeyboardButton(text="➕ Добавить 100 мл")],
        [KeyboardButton(text="➕ Добавить 250 мл")],
        [KeyboardButton(text="➖ Убрать 100 мл")],
        [KeyboardButton(text="➖ Убрать 250 мл")],
        [KeyboardButton(text="⬅️ Назад в меню")]
    ]
    return ReplyKeyboardMarkup(keyboard=buttons, resize_keyboard=True)


# Обработчики сообщений
@dp.message(F.text == "🌢🌢 Вода")
async def water_menu_handler(message: Message):
    user_id = message.from_user.id
    if not is_user_registered(user_id):
        await message.answer("Пожалуйста, сначала зарегистрируйтесь с помощью /register.")
        return
    await message.answer("Выберите действие:", reply_markup=water_menu())


@dp.message(F.text == "⬅️ Назад в меню")
async def back_to_main_menu(message: Message):
    await message.answer("Возвращаемся в главное меню:", reply_markup=main_menu())


async def modify_water_intake(message: Message, amount: int):
    user_id = message.from_user.id
    result = update_user_data(user_id, "current_water", amount)
    if not result:
        await message.answer("Произошла ошибка при обновлении данных. Пожалуйста, попробуйте снова.")
        return
    current_water, daily_water_target, _ = result
    if current_water >= daily_water_target:
        await message.answer(f"Добавлено {amount} мл воды. Вы достигли дневной нормы воды!")
    else:
        await message.answer(
            f"Добавлено {amount} мл воды. Текущий объем: {current_water} мл из {daily_water_target} мл.")


@dp.message(F.text == "➕ Добавить 100 мл")
async def add_100_ml(message: Message):
    await modify_water_intake(message, 100)


@dp.message(F.text == "➕ Добавить 250 мл")
async def add_250_ml(message: Message):
    await modify_water_intake(message, 250)


@dp.message(F.text == "➖ Убрать 100 мл")
async def remove_100_ml(message: Message):
    await modify_water_intake(message, -100)


@dp.message(F.text == "➖ Убрать 250 мл")
async def remove_250_ml(message: Message):
    await modify_water_intake(message, -250)


@dp.message(F.text == "🔔🔔 Управление уведомлениями")
async def manage_notifications_handler(message: Message):
    user_id = message.from_user.id
    if not is_user_registered(user_id):
        await message.answer("Пожалуйста, сначала зарегистрируйтесь с помощью /register.")
        return
    notifications_kb = ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="✅ Включить уведомления")],
            [KeyboardButton(text="❌ Выключить уведомления")],
            [KeyboardButton(text="⬅️ Назад в меню")]
        ],
        resize_keyboard=True
    )
    await message.answer("Выберите действие:", reply_markup=notifications_kb)


def update_training_notifications(user_id, status):
    rows = []
    updated = False
    try:
        with open(USER_DATA_FILE, mode="r", encoding="utf-8") as file:
            reader = csv.DictReader(file)
            rows = list(reader)

        for row in rows:
            if int(row["user_id"]) == user_id:
                row["training_notifications"] = status
                updated = True

        if not updated:
            logging.error(f"Пользователь с ID {user_id} не найден.")
            return False

        with open(USER_DATA_FILE, mode="w", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=rows[0].keys())
            writer.writeheader()
            writer.writerows(rows)
        return True
    except FileNotFoundError:
        logging.error("Файл с данными пользователей не найден.")
        return False
    except Exception as e:
        logging.error(f"Ошибка обновления данных: {e}")
        return False


@dp.message(F.text == "✅ Включить уведомления")
async def enable_notifications_handler(message: Message):
    user_id = message.from_user.id
    if update_training_notifications(user_id, "вкл"):
        await message.answer("Уведомления включены.", reply_markup=main_menu())
    else:
        await message.answer("Произошла ошибка. Убедитесь, что вы зарегистрированы.")


@dp.message(F.text == "❌ Выключить уведомления")
async def disable_notifications_handler(message: Message):
    user_id = message.from_user.id
    if update_training_notifications(user_id, "выкл"):
        await message.answer("Уведомления выключены.", reply_markup=main_menu())
    else:
        await message.answer("Произошла ошибка. Убедитесь, что вы зарегистрированы.")


@dp.message(F.text == "🤖 Общение с ИИ")
async def start_gigachat_conversation(message: Message):
    await message.answer("Выберите действие:", reply_markup=advice_menu())


@dp.message(F.text == "📝📝 Регистрация")
async def reg_button(message: Message):
    await message.answer(
        'Зарегистрируйтесь при помощи /register. Если вы уже зарегистрированы, то можете посмотреть свои данные в "Просмотр профиля"')


@dp.message(F.text == "📖📖 Начать")
async def beginning(message: Message):
    await message.answer(
        """Привет, пользователь!\nДанный бот предназначен для помощи в ведении здорового образа жизни.\n\nТы можешь:\n\n1. Зарегистрироваться с помощью кнопки '📝📝Регистрация'\n2. Просмотреть данные своего профиля с помощью кнопки '👤👤Просмотр профиля'\n3. Пообщаться с искусственным интеллектом — специалистом в области ЗОЖ и спросить его совета с помощью кнопки '🤖Общение с ИИ'\n4. Отредактировать количество выпитой воды с помощью кнопки '🌢🌢Вода'. Норма воды рассчитана на основе введенного веса\n5. Включить или выключить уведомления от бота: рассылка с напоминанием о тренировках, о необходимости выпить воды (до достижения дневной нормы)\n6. Отредактировать данные профиля с помощью кнопки '🖍🖍Редактировать данные'\n\nСчастливого пользования и удачи в достижении цели!""")


@dp.message(CommandStart())
async def cmd_start(message: Message):
    await message.answer("Привет! Я бот для отслеживания ваших данных. Используйте кнопки ниже:",
                         reply_markup=main_menu())


@dp.message(F.text == "Совет")
async def start_gigachat_dialog(message: Message, state: FSMContext):
    user_id = message.from_user.id
    await state.set_state(GigaChatDialog.active)
    await state.update_data(
        history=[{"role": "system", "content": "Ты специалист в области ведения здорового образа жизни."}])
    await message.answer("Я готов ответить на ваши вопросы. Задавайте!", reply_markup=advice_menu())


@dp.message(F.text == "Завершить")
async def end_gigachat_dialog(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Диалог завершен. Возвращаюсь в главное меню.", reply_markup=main_menu())


@dp.message(StateFilter(GigaChatDialog.active))
async def handle_gigachat_message(message: Message, state: FSMContext):
    user_id = message.from_user.id
    user_data = load_user_data(user_id)
    goal = user_data.get("goal", "Поддержание") if user_data else "Поддержание"
    data = await state.get_data()
    history = data.get("history", [])

    system_message = {
        "role": "system",
        "content": f"Ты специалист в области ведения здорового образа жизни. Цель пользователя: {goal}."
    }

    history.append({"role": "user", "content": message.text})

    llm = GigaChat(
        credentials=GigaChatKey,
        scope="GIGACHAT_API_PERS",
        model="GigaChat",
        verify_ssl_certs=False,
        streaming=False,
    )

    try:
        messages = [SystemMessage(content=system_message["content"])] + [HumanMessage(content=msg["content"]) for msg in
                                                                         history if msg["role"] == "user"]
        response = llm.invoke(messages)
        history.append({"role": "assistant", "content": response.content})
        await state.update_data(history=history)
        await message.answer(f"Ваш помощник: {response.content}")
    except Exception as e:
        logger.error(f"Ошибка GigaChat: {e}")
        await message.answer("Произошла ошибка при обращении к GigaChat. Попробуйте позже.")


@dp.message(Command("register"))
async def cmd_register(message: Message, state: FSMContext):
    if is_user_registered(message.from_user.id):
        await message.answer("Вы уже зарегистрированы.")
        return
    await message.answer("Введите ваше имя:")
    await state.set_state(RegistrationForm.name)


@dp.message(RegistrationForm.name)
async def input_name(message: Message, state: FSMContext):
    name = message.text.strip()
    if not name.isalpha() or len(name) < 2:
        await message.answer("Некорректное имя. Введите корректное имя (только буквы).")
        return
    await state.update_data(name=name)
    await message.answer("Введите ваш возраст:")
    await state.set_state(RegistrationForm.age)


@dp.message(RegistrationForm.age)
async def input_age(message: Message, state: FSMContext):
    age = message.text.strip()
    if not age.isdigit() or not (10 <= int(age) <= 100):
        await message.answer("Некорректный возраст. Введите возраст от 10 до 100.")
        return
    await state.update_data(age=int(age))
    await message.answer("Введите ваш email:")
    await state.set_state(RegistrationForm.email)


@dp.message(RegistrationForm.email)
async def input_email(message: Message, state: FSMContext):
    email = message.text.strip()
    if "@" not in email or "." not in email:
        await message.answer("Некорректный email. Введите корректный email-адрес.")
        return
    await state.update_data(email=email)
    await message.answer("Введите ваш вес (кг):")
    await state.set_state(RegistrationForm.weight)


@dp.message(RegistrationForm.weight)
async def input_weight(message: Message, state: FSMContext):
    weight = message.text.strip()
    if not weight.isdigit() or int(weight) < 30:
        await message.answer("Некорректный вес. Введите вес от 30 кг.")
        return
    await state.update_data(weight=int(weight))
    goal_markup = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Похудение", callback_data="goal_lose_weight")],
        [InlineKeyboardButton(text="Поддержание", callback_data="goal_maintain")],
        [InlineKeyboardButton(text="Набор массы", callback_data="goal_gain_weight")]
    ])
    await message.answer("Выберите вашу цель:", reply_markup=goal_markup)
    await state.set_state(RegistrationForm.goal)


@dp.callback_query(RegistrationForm.goal)
async def input_goal(callback_query: CallbackQuery, state: FSMContext):
    goal_map = {
        "goal_lose_weight": "Похудение",
        "goal_maintain": "Поддержание",
        "goal_gain_weight": "Набор массы"
    }
    goal = goal_map.get(callback_query.data)
    if not goal:
        await callback_query.message.answer("Некорректная цель. Попробуйте снова.")
        return

    user_data = await state.get_data()
    user_id = callback_query.from_user.id
    save_user_data(user_id, user_data['name'], user_data['age'], user_data['email'], user_data['weight'], goal)
    await callback_query.message.answer(
        f"Регистрация завершена!\nИмя: {user_data['name']}\nВозраст: {user_data['age']}\nEmail: {user_data['email']}\nВес: {user_data['weight']}\nЦель: {goal}",
        reply_markup=main_menu()
    )
    await state.clear()


@dp.message(Command("profile"))
async def cmd_profile(message: Message):
    user_id = message.from_user.id
    user_data = load_user_data(user_id)
    if user_data is None:
        await message.answer("Вы не зарегистрированы. Используйте команду /register.")
        return

    current_water = int(user_data.get('current_water', 0))
    daily_water_target = int(user_data.get('daily_water_target', 0))
    training_notifications = user_data.get('training_notifications', 'выкл')

    user_info = (
        f"Ваш профиль:\n"
        f"Имя: {user_data['name']}\n"
        f"Возраст: {user_data['age']}\n"
        f"Email: {user_data['email']}\n"
        f"Вес: {user_data['weight']} кг\n"
        f"Цель: {user_data['goal']}\n"
        f"Выпито за день: {current_water} мл\n"
        f"Цель воды на день: {daily_water_target} мл\n"
        f"Напоминания о тренировках: {training_notifications}\n"
    )
    await message.answer(user_info)


@dp.message(F.text == "👤👤 Просмотр профиля")
async def profile(message: Message):
    await cmd_profile(message)


main_menu_markup = InlineKeyboardMarkup(inline_keyboard=[
    [InlineKeyboardButton(text="Регистрация", callback_data="register")],
    [InlineKeyboardButton(text="Профиль", callback_data="profile")],
    [InlineKeyboardButton(text="Обратная связь", callback_data="feedback")],
])


@dp.message(Command("menu"))
async def cmd_menu(message: Message):
    await message.answer("Главное меню:", reply_markup=main_menu_markup)


@dp.callback_query()
async def menu_handler(callback_query: CallbackQuery):
    data = callback_query.data
    if data == "register":
        await cmd_register(callback_query.message, FSMContext(dp.storage))
    elif data == "profile":
        await cmd_profile(callback_query.message)
    elif data == "feedback":
        await callback_query.message.answer("Вы можете отправить свои отзывы сюда: feedback@example.com")
    await callback_query.answer()


class GigaChatDialogue(StatesGroup):
    chatting = State()


user_chat_history = {}


@dp.message(F.text == "Совет")
async def cmd_advice(message: Message, state: FSMContext):
    await state.set_state(GigaChatDialogue.chatting)
    await message.answer(
        'Теперь вы можете задать свой вопрос. Чтобы завершить диалог и вернуться в меню, напишите "Завершить".')


@dp.message(GigaChatDialogue.chatting)
async def gigachat_handler(message: Message, state: FSMContext):
    user_id = message.from_user.id
    user_message = message.text.strip()

    if user_id not in user_chat_history:
        user_chat_history[user_id] = []

    if user_message.lower() == "завершить":
        await state.clear()
        await message.answer("Диалог завершен. Вы вернулись в главное меню.", reply_markup=main_menu())
        return

    user_chat_history[user_id].append({"role": "user", "content": user_message})

    try:
        url = "https://ngw.devices.sberbank.ru:9443/api/v2/oauth"
        payload = {
            'scope': 'GIGACHAT_API_PERS',
            'context': "Совет для достижения цели",
        }
        headers = {
            'Content-Type': "application/x-www-form-urlencoded",
            'Accept': 'application/json',
            'Authorization': f"Bearer {GigaChatKey}",
        }

        response = requests.post(url, headers=headers, data=payload, verify=False)
        response.raise_for_status()
        giga_token = response.json()['access_token']

        # Дальнейшая обработка запроса к GigaChat API
        # ... (код для отправки сообщения и получения ответа)

        ai_reply = "Заглушка для ответа GigaChat"

    except Exception as e:
        ai_reply = f"Ошибка: {str(e)}"

    user_chat_history[user_id].append({"role": "assistant", "content": ai_reply})
    await message.answer(ai_reply)


@dp.message(Command("chat"))
async def start_gigachat_dialogue(message: Message, state: FSMContext):
    user_id = message.from_user.id
    if user_id not in user_chat_history:
        user_chat_history[user_id] = []

    await state.set_state(GigaChatDialogue.chatting)
    await message.answer(
        "Вы начали диалог с GigaChat. Напишите ваше сообщение или отправьте 'Завершить' для выхода.",
        reply_markup=ReplyKeyboardMarkup(
            keyboard=[[KeyboardButton(text="Завершить")]], resize_keyboard=True
        ),
    )


async def update_gigachat_state(user_id, new_goal):
    # Реализация обновления состояния GigaChat
    pass


async def send_water_reminders():
    try:
        with open(USER_DATA_FILE, mode='r', newline='', encoding='utf-8') as file:
            reader = csv.DictReader(file)
            for row in reader:
                user_id = int(row['user_id'])
                current_water = int(row.get('current_water', 0))
                daily_water_target = int(row.get('daily_water_target', 0))
                if current_water < daily_water_target:
                    try:
                        await bot.send_message(
                            user_id,
                            f"🌢🌢 Напоминание: вы выпили {current_water} мл из {daily_water_target} мл. Не забывайте пить воду!"
                        )
                    except Exception as e:
                        logger.error(f"Ошибка отправки сообщения пользователю {user_id}: {e}")
    except Exception as e:
        logger.error(f"Ошибка при отправке напоминаний о воде: {e}")


def reset_daily_water():
    rows = []
    try:
        with open(USER_DATA_FILE, mode="r", encoding="utf-8") as file:
            reader = csv.reader(file)
            header = next(reader)
            for row in reader:
                row[6] = "0"  # Обнуляем колонку "current_water"
                rows.append(row)

        with open(USER_DATA_FILE, mode="w", newline="", encoding="utf-8") as file:
            writer = csv.writer(file)
            writer.writerow(header)
            writer.writerows(rows)
    except Exception as e:
        logging.error(f"Ошибка сброса воды: {e}")


scheduler.add_job(reset_daily_water, CronTrigger(hour=23, minute=59, timezone='Europe/Moscow'))
scheduler.add_job(send_water_reminders, IntervalTrigger(hours=1))


@dp.message(Command("water"))
async def add_water(message: Message):
    user_id = message.from_user.id
    user_data = load_user_data(user_id)
    if user_data is None:
        await message.answer("Пожалуйста, сначала зарегистрируйтесь с помощью /register.")
        return

    try:
        amount = int(message.text.split()[1])
        result = update_user_data(user_id, "current_water", amount)
        if result:
            current_water, daily_water_target, _ = result
            if current_water >= daily_water_target:
                await message.answer(f"Добавлено {amount} мл воды. Вы достигли дневной нормы воды!")
            else:
                await message.answer(f"Добавлено {amount} мл воды. Выпито: {current_water}/{daily_water_target} мл.")
        else:
            await message.answer("Произошла ошибка при обновлении данных.")
    except (IndexError, ValueError):
        await message.answer("Пожалуйста, укажите количество воды, например: /water 250")


training_kb = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text="✅ Включить уведомления")],
        [KeyboardButton(text="❌ Выключить уведомления")],
    ],
    resize_keyboard=True
)


@dp.message(F.text == "✅ Включить уведомления")
async def enable_training_notifications(message: Message):
    user_id = message.from_user.id
    if update_training_notifications(user_id, "on"):
        await message.answer("Уведомления включены.", reply_markup=training_kb)
    else:
        await message.answer("Произошла ошибка. Убедитесь, что вы зарегистрированы.")


@dp.message(F.text == "❌ Выключить уведомления")
async def disable_training_notifications(message: Message):
    user_id = message.from_user.id
    if update_training_notifications(user_id, "off"):
        await message.answer("Уведомления выключены.", reply_markup=training_kb)
    else:
        await message.answer("Произошла ошибка. Убедитесь, что вы зарегистрированы.")


@dp.message(Command("feedback"))
async def for_feedback(message: Message):
    await message.answer(
        "Вы можете отправить обратную связь на почту: vdgorbunov@edu.hse.ru или soalvasileva@edu.hse.ru")


edit_markup = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text="Изменить имя")],
        [KeyboardButton(text="Изменить возраст")],
        [KeyboardButton(text="Изменить email")],
        [KeyboardButton(text="Изменить вес")],
        [KeyboardButton(text="Изменить цель")],
    ],
    resize_keyboard=True
)


@dp.message(F.text == "🖍🖍 Редактировать данные")
async def cmd_edit(message: Message):
    user_id = message.from_user.id
    if not is_user_registered(user_id):
        await message.answer("Пожалуйста, сначала зарегистрируйтесь с помощью /register.")
        return
    await message.answer("Что вы хотите изменить?", reply_markup=edit_markup)


@dp.message(F.text == "Изменить имя")
async def edit_name(message: Message, state: FSMContext):
    await message.answer("Введите новое имя:")
    await state.set_state(EditForm.name)


@dp.message(F.text == "Изменить возраст")
async def edit_age(message: Message, state: FSMContext):
    await message.answer("Введите новый возраст:")
    await state.set_state(EditForm.age)


@dp.message(F.text == "Изменить email")
async def edit_email(message: Message, state: FSMContext):
    await message.answer("Введите новый email:")
    await state.set_state(EditForm.email)


@dp.message(F.text == "Изменить вес")
async def edit_weight(message: Message, state: FSMContext):
    await message.answer("Введите новый вес:")
    await state.set_state(EditForm.weight)


@dp.message(F.text == "Изменить цель")
async def edit_goal(message: Message, state: FSMContext):
    user_id = message.from_user.id
    logging.info(f"Пользователь {user_id} начал изменение цели.")
    goal_markup = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Похудение", callback_data="goal_lose_weight")],
        [InlineKeyboardButton(text="Поддержание", callback_data="goal_maintain")],
        [InlineKeyboardButton(text="Набор массы", callback_data="goal_gain_weight")]
    ])
    await message.answer("Выберите новую цель:", reply_markup=goal_markup)
    await state.set_state(EditForm.goal)


@dp.message(EditForm.name)
async def save_name(message: Message, state: FSMContext):
    user_id = message.from_user.id
    new_name = message.text.strip()
    if not new_name.isalpha() or len(new_name) < 2:
        await message.answer("Некорректное имя. Введите корректное имя (только буквы).")
        return
    if update_user_data(user_id, "name", new_name):
        await message.answer(f"Имя успешно изменено на {new_name}.", reply_markup=main_menu())
    else:
        await message.answer("Произошла ошибка при обновлении данных.")
    await state.clear()


@dp.message(EditForm.age)
async def save_age(message: Message, state: FSMContext):
    user_id = message.from_user.id
    new_age = message.text.strip()
    if not new_age.isdigit() or not (10 <= int(new_age) <= 100):
        await message.answer("Некорректный возраст. Введите возраст от 10 до 100.")
        return
    if update_user_data(user_id, "age", int(new_age)):
        await message.answer(f"Возраст успешно изменен на {new_age}.", reply_markup=main_menu())
    else:
        await message.answer("Произошла ошибка при обновлении данных.")
    await state.clear()


@dp.message(EditForm.email)
async def save_email(message: Message, state: FSMContext):
    user_id = message.from_user.id
    new_email = message.text.strip()
    if "@" not in new_email or "." not in new_email:
        await message.answer("Некорректный email. Введите корректный email-адрес.")
        return
    if update_user_data(user_id, "email", new_email):
        await message.answer(f"Email успешно изменен на {new_email}.", reply_markup=main_menu())
    else:
        await message.answer("Произошла ошибка при обновлении данных.")
    await state.clear()


@dp.message(EditForm.weight)
async def save_weight(message: Message, state: FSMContext):
    user_id = message.from_user.id
    new_weight = message.text.strip()
    if not new_weight.isdigit() or int(new_weight) < 30:
        await message.answer("Некорректный вес. Введите вес от 30 кг.")
        return
    if update_user_data(user_id, "weight", int(new_weight)):
        await message.answer(f"Вес успешно изменен на {new_weight} кг.", reply_markup=main_menu())
    else:
        await message.answer("Произошла ошибка при обновлении данных.")
    await state.clear()


@dp.callback_query(EditForm.goal)
async def save_target(callback_query: CallbackQuery, state: FSMContext):
    user_id = callback_query.from_user.id
    goal_map = {
        "goal_lose_weight": "Похудение",
        "goal_maintain": "Поддержание",
        "goal_gain_weight": "Набор массы"
    }
    new_goal = goal_map.get(callback_query.data)
    if not new_goal:
        await callback_query.message.answer("Некорректная цель. Попробуйте снова.")
        return

    logging.info(f"Пользователь {user_id} пытается обновить цель на {new_goal}")
    if update_user_data(user_id, "goal", new_goal):
        await callback_query.message.answer(f"Цель успешно изменена на {new_goal}.", reply_markup=main_menu())
    else:
        await callback_query.message.answer("Произошла ошибка при обновлении данных.")

    logging.info(f"Цель пользователя {user_id} обновлена на {new_goal}")
    await state.clear()
    logging.info(f"Состояние пользователя {user_id} очищено")
    await update_gigachat_state(user_id, new_goal)


@dp.message()
async def unknown_message(message: Message):
    await message.answer("Команда не распознана. Пожалуйста, выберите действие из меню.", reply_markup=main_menu())


async def set_bot_commands():
    commands = [
        BotCommand(command="start", description="Начать работу с ботом"),
        BotCommand(command="register", description="Регистрация"),
        BotCommand(command="profile", description="Просмотр профиля"),
        BotCommand(command="feedback", description="Оставить отзыв"),
    ]
    await bot.set_my_commands(commands)


async def start_bot_with_menu():
    await set_bot_commands()


async def main_with_menu():
    await start_bot_with_menu()
    scheduler.start()
    try:
        print("Бот запущен...")
        await bot.delete_webhook(drop_pending_updates=True)
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        scheduler.shutdown()
        await bot.session.close()
        print("Бот остановлен.")


if __name__ == "__main__":
    nest_asyncio.apply()
    try:
        asyncio.run(main_with_menu())
    except KeyboardInterrupt:
        print("Бот остановлен.")