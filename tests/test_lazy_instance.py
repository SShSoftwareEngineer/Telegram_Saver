"""
Tests of `LazyInstance`, the holder of the shared handlers: created on the first call and only once (also when several
threads ask at once), a failed creation is not remembered, `set` and `reset` for the tests.
Тесты `LazyInstance` - держателя общих обработчиков: создается при первом вызове и только один раз (в том числе когда
запрашивают несколько потоков сразу), неудачное создание не запоминается, `set` и `reset` для тестов.
"""

from threading import Barrier, Thread
from types import SimpleNamespace
from typing import Any
from utils import LazyInstance


def test_not_created_before_the_first_get_and_created_once() -> None:
    """The factory is not called at once (the handler connects to Telegram), and is called only once
    Фабрика не вызывается сразу (обработчик подключается к Telegram) и вызывается только один раз"""
    calls: list[int] = []

    def factory() -> SimpleNamespace:
        calls.append(1)
        return SimpleNamespace()

    holder = LazyInstance(factory)
    assert not calls
    assert holder.get() is holder.get()
    assert len(calls) == 1


def test_threads_asking_at_once_get_one_instance() -> None:
    """Eight threads start together: one instance is created, all of them get it
    Восемь потоков стартуют вместе: создается один экземпляр, все получают его"""
    calls: list[int] = []
    results: list[Any] = []
    start = Barrier(8)

    def factory() -> SimpleNamespace:
        calls.append(1)
        return SimpleNamespace()

    holder = LazyInstance(factory)

    def ask() -> None:
        start.wait()
        results.append(holder.get())

    threads = [Thread(target=ask) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(calls) == 1
    assert len(results) == 8 and all(item is results[0] for item in results)


def test_failed_creation_is_not_remembered() -> None:
    """A login that failed is tried again on the next call (nothing half-made stays)
    Неудавшийся вход пробуется снова при следующем вызове (ничего недоделанного не остается)"""
    attempts = []

    def factory() -> SimpleNamespace:
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError('login failed')
        return SimpleNamespace()

    holder = LazyInstance(factory)
    try:
        holder.get()
    except RuntimeError:
        pass
    assert holder.get() is holder.get()
    assert len(attempts) == 2


def test_set_and_reset_for_the_tests() -> None:
    """`set` puts a fake instead of the real one (the factory is not called); `reset` makes the next `get` create
    a new one / `set` ставит заглушку вместо настоящего (фабрика не вызывается); после `reset` создается новый"""
    calls: list[int] = []

    def factory() -> SimpleNamespace:
        calls.append(1)
        return SimpleNamespace(real=True)

    holder = LazyInstance(factory)
    fake = SimpleNamespace(real=False)
    holder.set(fake)
    assert holder.get() is fake and not calls
    holder.reset()
    assert holder.get() is not fake and len(calls) == 1
