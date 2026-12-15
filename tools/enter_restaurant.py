"""One restaurant-entry click; verify the return-to-farm icon, never orders."""
import json
import time

try:
    from .configure_field_employee import (
        Win32Controller,
        find_window, screenshot,
    )
    from .order_template_click import template_hit, click_template_node
except ImportError:
    from configure_field_employee import (
        Win32Controller,
        find_window, screenshot,
    )
    from order_template_click import template_hit, click_template_node


def restaurant_visible(frame):
    farm = template_hit(frame, 'VerifyFarmEntryVisible') or template_hit(frame, 'ClickFarmEntryAlert')
    if not farm:
        return False
    restaurant = template_hit(frame, 'VerifyRestaurantEntryVisible')
    if not restaurant:
        return True
    # In 108 the map icon above the farm button can also match the restaurant
    # template. Require the distinct lower button AND the order notice board.
    return bool(isinstance(farm,tuple) and isinstance(restaurant,tuple)
                and farm[1][1] >= 1240 and restaurant[1][1] < 1210
                and (template_hit(frame,'NormalOrdersClickNoticeBoard')
                     or template_hit(frame,'NormalOrdersClickEmptyNoticeBoard')))


def enter_restaurant(controller):
    frame = screenshot(controller)
    if restaurant_visible(frame):
        time.sleep(.3)
        if restaurant_visible(screenshot(controller)):
            return dict(status='already_in_restaurant', clicks=0)
        raise RuntimeError('restaurant state not confirmed; no click')
    if template_hit(frame, 'ClickRestaurantEntry') is None:
        raise RuntimeError('restaurant entry not recognized; no click')
    if not click_template_node(controller, 'ClickRestaurantEntry', frame):
        raise RuntimeError('restaurant entry click failed')
    confirmed = 0
    for _ in range(10):
        time.sleep(.3)
        confirmed = confirmed + 1 if restaurant_visible(screenshot(controller)) else 0
        if confirmed >= 2:
            return dict(status='entered', clicks=1)
    raise RuntimeError('restaurant entry not confirmed; stopped without a second click')


def main():
    controller = Win32Controller(hWnd=find_window())
    try:
        controller.set_screenshot_target_short_side(720)
        if not controller.post_connection().wait().succeeded:
            raise RuntimeError('Maa connection failed')
        print(json.dumps(dict(task='enter_restaurant', **enter_restaurant(controller)), ensure_ascii=False), flush=True)
        return 0
    finally:
        controller.__del__()
        controller._handle = None


if __name__ == '__main__':
    raise SystemExit(main())
