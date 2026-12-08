from aiogram.fsm.state import State, StatesGroup


class MusicStates(StatesGroup):
    SEARCH: State = State()
    RESULTS: State = State()


class MediaStates(StatesGroup):
    DL: State = State()
    MEDIA: State = State()


class AdminStates(StatesGroup):
    AD: State = State()
    AD_CONFIRM: State = State()
    CHAN: State = State()
    COOKIES: State = State()
    CAPTION: State = State()
