"""Source polling and company-check workers owned by the application lifecycle."""
from concurrent.futures import ThreadPoolExecutor
import logging
from threading import Event as ThreadEvent, Thread
from time import monotonic

from backend.app.services.company_check import check_company
from backend.app.services.ingestion import DEBT_JOB, FINANCIAL_JOB, HEADCOUNT_JOB, OFFENCES_JOB

LOGGER = logging.getLogger(__name__)


class Scheduler:
    def __init__(self, collector, interval_override=0):
        self.collector = collector
        self.jobs = collector.jobs()
        self.interval_override = interval_override
        self.stop = ThreadEvent()
        self.wake = ThreadEvent()
        self.manual = ThreadEvent()
        self.thread = Thread(target=self.loop, name="radar-ingestion", daemon=True)

    def start(self):
        self.thread.start()

    def refresh(self):
        if not self.thread.is_alive():
            return False
        self.manual.set()
        self.wake.set()
        return True

    def close(self):
        self.stop.set()
        self.wake.set()
        if self.thread.is_alive():
            self.thread.join(timeout=2)

    def loop(self):
        pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix="radar-source")
        debt_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="radar-archives")
        company_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="radar-company")
        company_task = None
        due = dict.fromkeys(self.jobs, 0.0)
        pending = {}
        try:
            while not self.stop.is_set():
                if company_task is None or company_task.done():
                    if job := self.collector.store.claim_company_check():
                        company_task = company_pool.submit(self.run_company_check, job)
                manual = self.manual.is_set()
                self.manual.clear()
                for name, (interval, fn) in self.jobs.items():
                    task = pending.get(name)
                    clock = monotonic()
                    if task and not task.done():
                        continue
                    if task:
                        del pending[name]
                        delay = self.interval_override or interval
                        # A transient outage should not defer the next attempt for hours.
                        if task.exception() is not None or not task.result():
                            delay = min(delay, 300)
                        due[name] = clock + delay
                    if manual or due[name] <= clock:
                        executor = debt_pool if name in {DEBT_JOB, FINANCIAL_JOB, HEADCOUNT_JOB, OFFENCES_JOB} else pool
                        pending[name] = executor.submit(self.collector.run, name, fn)
                self.wake.wait(1)
                self.wake.clear()
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
            debt_pool.shutdown(wait=False, cancel_futures=True)
            company_pool.shutdown(wait=False, cancel_futures=True)

    def run_company_check(self, job):
        try:
            status, report = check_company(self.collector.store, job)
        except Exception as error:
            LOGGER.error('Company check failed for %s (%s)', job['inn'], type(error).__name__)
            status, report = 'error', {'message': 'Проверка прервалась. Её можно повторить из карточки.'}
        self.collector.store.finish_company_check(job, status, report)
