from aiogram.fsm.state import State, StatesGroup


class BroadcastStates(StatesGroup):
    waiting_message = State()
    waiting_buttons = State()
    preview = State()


class SubscriptionStates(StatesGroup):
    waiting_chat = State()
    waiting_link = State()
    waiting_link_button = State()
    waiting_external = State()


class AIStates(StatesGroup):
    waiting_ai_receipt = State()


class SettingsStates(StatesGroup):
    waiting_signature = State()
    waiting_cookies = State()
