"""
人工测试脚本 —— 用真实 HTTP 请求验证下载器核心功能

运行方式: python examples/test_real.py

测试场景:
  1. 正常下载（200）
  2. 重试后成功（先 500 再 200，用概率模拟）
  3. 不可恢复的失败（404）
  4. 超时重试
  5. POST 请求 + JSON 数据
  6. meta 数据透传 + 失败上报
  7. 进度回调
  8. 失败任务重跑
"""
import logging
from bw_retry_downloader import Downloader, Task, RetryPolicy

# 开启日志，观察重试过程
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)


def test_basic():
    """场景1: 基本下载，全部成功"""
    print("\n" + "=" * 60)
    print("场景1: 基本下载（10个请求，全部应该成功）")
    print("=" * 60)

    with Downloader(workers=3) as dl:
        tasks = [
            Task(url=f"https://httpbin.org/get?id={i}", meta={"id": i})
            for i in range(10)
        ]
        dl.add_tasks(tasks)
        report = dl.run(
            on_progress=lambda done, total, r: print(
                f"  [{done}/{total}] {'OK' if r.success else 'FAIL'} {r.task.url}"
            )
        )
    print(report.summary())


def test_mixed_status():
    """场景2: 混合状态码（200 + 404 + 500）"""
    print("\n" + "=" * 60)
    print("场景2: 混合状态码（200正常 + 404不重试 + 500会重试）")
    print("=" * 60)

    # 减少重试次数和间隔，加快测试速度
    policy = RetryPolicy(
        fast_retries=1, slow_retries=1,
        fast_delay=0.5, slow_delay_base=1.0,
        jitter=False,
    )

    with Downloader(workers=3, retry_policy=policy) as dl:
        dl.add_tasks([
            # 正常请求
            Task(url="https://httpbin.org/get", meta={"type": "正常"}),
            # 404 不会重试，直接标记失败
            Task(url="https://httpbin.org/status/404", meta={"type": "404"}),
            # 500 会重试，最终失败
            Task(url="https://httpbin.org/status/500", meta={"type": "500"}),
            # 502 会重试，最终失败
            Task(url="https://httpbin.org/status/502", meta={"type": "502"}),
        ])
        report = dl.run()

    print(report.summary())
    print("\n验证:")
    print(f"  成功数应为 1: {'PASS' if report.success_count == 1 else 'FAIL'}")
    print(f"  失败数应为 3: {'PASS' if report.failed_count == 3 else 'FAIL'}")

    # 检查 meta 透传
    for r in report.failed:
        print(f"  失败任务 meta={r.task.meta}, 原因={r.error}, 尝试={r.attempts}次")


def test_timeout():
    """场景3: 超时测试"""
    print("\n" + "=" * 60)
    print("场景3: 超时测试（请求会延迟5秒，但超时设为2秒）")
    print("=" * 60)

    policy = RetryPolicy(
        fast_retries=1, slow_retries=0,
        fast_delay=0.3, jitter=False,
    )

    with Downloader(workers=1, retry_policy=policy) as dl:
        dl.add_task(Task(
            url="https://httpbin.org/delay/5",  # 服务端延迟5秒
            timeout=2.0,                         # 客户端2秒超时
            meta={"test": "timeout"},
        ))
        report = dl.run()

    print(report.summary())
    if report.failed:
        r = report.failed[0]
        print(f"  超时异常类型: {r.error}")
        print(f"  尝试次数: {r.attempts}")
        print(f"  meta 保留: {r.task.meta}")


def test_post_json():
    """场景4: POST + JSON 数据"""
    print("\n" + "=" * 60)
    print("场景4: POST 请求 + JSON 数据")
    print("=" * 60)

    with Downloader(workers=1) as dl:
        dl.add_task(Task(
            url="https://httpbin.org/post",
            method="POST",
            json={"name": "测试", "value": 123},
            headers={"X-Custom": "hello"},
            meta={"action": "create"},
        ))
        report = dl.run()

    print(report.summary())
    if report.success:
        import json
        data = json.loads(report.success[0].text)
        print(f"  服务端收到的 JSON: {data.get('json')}")
        print(f"  服务端收到的 Header: X-Custom={data.get('headers', {}).get('X-Custom')}")


def test_retry_report():
    """场景5: 完整的失败上报 + 重跑流程"""
    print("\n" + "=" * 60)
    print("场景5: 失败上报 + 重跑失败任务")
    print("=" * 60)

    policy = RetryPolicy(
        fast_retries=1, slow_retries=0,
        fast_delay=0.3, jitter=False,
    )

    with Downloader(workers=3, retry_policy=policy) as dl:
        # 模拟业务场景：采集一批商品
        dl.add_tasks([
            Task(url="https://httpbin.org/get?id=1001", meta={"product_id": 1001}),
            Task(url="https://httpbin.org/get?id=1002", meta={"product_id": 1002}),
            Task(url="https://httpbin.org/status/503", meta={"product_id": 1003}),  # 会失败
            Task(url="https://httpbin.org/get?id=1004", meta={"product_id": 1004}),
            Task(url="https://httpbin.org/status/500", meta={"product_id": 1005}),  # 会失败
        ])

        # 第一轮
        print("\n--- 第一轮采集 ---")
        report = dl.run()
        print(report.summary())

        # 业务上报失败
        if report.failed:
            print("\n业务上报（模拟写数据库）:")
            for r in report.failed:
                print(f"  UPDATE products SET status='failed', "
                      f"error='{r.error}' WHERE id={r.task.meta['product_id']}")

            # 获取失败任务，可以修改 URL 后重跑
            failed = report.failed_tasks()
            print(f"\n失败任务数: {len(failed)}, URL: {report.failed_urls()}")


def test_hooks():
    """场景6: 钩子机制测试"""
    print("\n" + "=" * 60)
    print("场景6: before_request + after_response 钩子")
    print("=" * 60)

    from dataclasses import replace

    def add_ua(task):
        """请求前: 添加 User-Agent"""
        headers = dict(task.headers or {})
        headers["User-Agent"] = "bw-retry-downloader/0.1.0"
        return replace(task, headers=headers)

    def validate(result):
        """响应后: 检查响应内容"""
        if result.success and result.text:
            import json
            data = json.loads(result.text)
            ua = data.get("headers", {}).get("User-Agent", "")
            if "bw-retry-downloader" not in ua:
                result.success = False
                result.error = "UA 未生效"
        return result

    with Downloader(workers=1, before_request=add_ua, after_response=validate) as dl:
        dl.add_task(Task(url="https://httpbin.org/get", meta={"test": "hooks"}))
        report = dl.run()

    print(report.summary())
    if report.success:
        import json
        data = json.loads(report.success[0].text)
        ua = data["headers"]["User-Agent"]
        print(f"  服务端看到的 UA: {ua}")
        print(f"  钩子生效: {'PASS' if 'bw-retry-downloader' in ua else 'FAIL'}")


if __name__ == "__main__":
    print("bw-retry-downloader 人工测试")
    print("使用 httpbin.org 公共测试服务")

    test_basic()
    test_mixed_status()
    test_timeout()
    test_post_json()
    test_retry_report()
    test_hooks()

    print("\n" + "=" * 60)
    print("所有场景测试完毕！")
    print("=" * 60)
