from app.bot.keyboards import contact_request_keyboard, main_reply_keyboard


def test_main_reply_keyboard_has_color_styles():
    keyboard = main_reply_keyboard()
    buttons = [button for row in keyboard.keyboard for button in row]

    assert [button.text for button in buttons] == [
        "👤 Kabinet",
        "🔗 Taklif qilish",
        "💰 Balans",
        "📜 Tarix",
        "📩 Aloqa",
    ]
    assert [button.style for button in buttons] == [
        "primary",
        "success",
        "success",
        "primary",
        "primary",
    ]


def test_contact_request_button_keeps_contact_sharing_and_success_style():
    keyboard = contact_request_keyboard()
    button = keyboard.keyboard[0][0]

    assert button.request_contact is True
    assert button.style == "success"
