# ABOUTME: Test suite for Ralph Orchestrator core functionality
# ABOUTME: Validates orchestration loop, safety mechanisms, and metrics

"""Tests for Ralph Orchestrator."""

import asyncio
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch, MagicMock, AsyncMock
from pathlib import Path
import tempfile

import pytest

from ralph_orchestrator.orchestrator import RalphOrchestrator
from ralph_orchestrator.metrics import Metrics, CostTracker
from ralph_orchestrator.safety import SafetyGuard
from ralph_orchestrator.context import ContextManager
from ralph_orchestrator.adapters.base import ToolResponse


class TestMetrics(unittest.TestCase):
    """Test metrics tracking."""
    
    def test_metrics_initialization(self):
        """Test metrics initialization."""
        metrics = Metrics()
        
        self.assertEqual(metrics.iterations, 0)
        self.assertEqual(metrics.successful_iterations, 0)
        self.assertEqual(metrics.failed_iterations, 0)
        self.assertEqual(metrics.errors, 0)
    
    def test_success_rate_calculation(self):
        """Test success rate calculation."""
        metrics = Metrics()
        
        # Test with no iterations
        self.assertEqual(metrics.success_rate(), 0.0)
        
        # Test with some successes and failures
        metrics.successful_iterations = 8
        metrics.failed_iterations = 2
        self.assertEqual(metrics.success_rate(), 0.8)
    
    def test_metrics_to_dict(self):
        """Test converting metrics to dictionary."""
        metrics = Metrics()
        metrics.iterations = 10
        metrics.successful_iterations = 8
        
        data = metrics.to_dict()
        self.assertEqual(data["iterations"], 10)
        self.assertEqual(data["successful_iterations"], 8)
        self.assertIn("elapsed_hours", data)
        self.assertIn("success_rate", data)


class TestCostTracker(unittest.TestCase):
    """Test cost tracking."""
    
    def test_cost_tracker_initialization(self):
        """Test cost tracker initialization."""
        tracker = CostTracker()
        
        self.assertEqual(tracker.total_cost, 0.0)
        self.assertEqual(len(tracker.costs_by_tool), 0)
        self.assertEqual(len(tracker.usage_history), 0)
    
    def test_add_usage_claude(self):
        """Test adding Claude usage."""
        tracker = CostTracker()
        
        # Add 1000 input tokens and 500 output tokens
        cost = tracker.add_usage("claude", 1000, 500)
        
        # Claude costs: $0.003 per 1K input, $0.015 per 1K output
        expected_cost = (1000/1000) * 0.003 + (500/1000) * 0.015
        self.assertAlmostEqual(cost, expected_cost, places=5)
        self.assertAlmostEqual(tracker.total_cost, expected_cost, places=5)
        self.assertIn("claude", tracker.costs_by_tool)
    
    def test_add_usage_free_tier(self):
        """Test adding usage for free tools."""
        tracker = CostTracker()
        
        cost = tracker.add_usage("qchat", 10000, 5000)
        
        self.assertEqual(cost, 0.0)
        self.assertEqual(tracker.total_cost, 0.0)
    
    def test_get_summary(self):
        """Test getting cost summary."""
        tracker = CostTracker()
        tracker.add_usage("claude", 1000, 500)
        tracker.add_usage("gemini", 1000, 500)
        
        summary = tracker.get_summary()
        self.assertIn("total_cost", summary)
        self.assertIn("costs_by_tool", summary)
        self.assertEqual(summary["usage_count"], 2)


class TestSafetyGuard(unittest.TestCase):
    """Test safety mechanisms."""
    
    def test_safety_guard_initialization(self):
        """Test safety guard initialization."""
        guard = SafetyGuard(
            max_iterations=50,
            max_runtime=3600,
            max_cost=5.0
        )
        
        self.assertEqual(guard.max_iterations, 50)
        self.assertEqual(guard.max_runtime, 3600)
        self.assertEqual(guard.max_cost, 5.0)
    
    def test_iteration_limit_check(self):
        """Test iteration limit checking."""
        guard = SafetyGuard(max_iterations=10)
        
        # Within limit
        result = guard.check(5, 100, 1.0)
        self.assertTrue(result.passed)
        
        # At limit
        result = guard.check(10, 100, 1.0)
        self.assertFalse(result.passed)
        self.assertIn("iterations", result.reason)
    
    def test_runtime_limit_check(self):
        """Test runtime limit checking."""
        guard = SafetyGuard(max_runtime=3600)
        
        # Within limit
        result = guard.check(5, 1800, 1.0)
        self.assertTrue(result.passed)
        
        # Over limit
        result = guard.check(5, 3700, 1.0)
        self.assertFalse(result.passed)
        self.assertIn("runtime", result.reason)
    
    def test_cost_limit_check(self):
        """Test cost limit checking."""
        guard = SafetyGuard(max_cost=5.0)
        
        # Within limit
        result = guard.check(5, 100, 2.5)
        self.assertTrue(result.passed)
        
        # Over limit
        result = guard.check(5, 100, 5.5)
        self.assertFalse(result.passed)
        self.assertIn("cost", result.reason)
    
    def test_consecutive_failure_tracking(self):
        """Test consecutive failure tracking."""
        guard = SafetyGuard(consecutive_failure_limit=3)
        
        # Record some failures
        guard.record_failure()
        guard.record_failure()
        
        # Still within limit
        result = guard.check(1, 100, 1.0)
        self.assertTrue(result.passed)
        
        # Hit the limit
        guard.record_failure()
        result = guard.check(1, 100, 1.0)
        self.assertFalse(result.passed)
        self.assertIn("failures", result.reason)
        
        # Success resets counter
        guard.record_success()
        result = guard.check(1, 100, 1.0)
        self.assertTrue(result.passed)


class TestContextManager(unittest.TestCase):
    """Test context management."""
    
    def test_context_manager_initialization(self):
        """Test context manager initialization."""
        with tempfile.NamedTemporaryFile(mode='w', suffix='.md', delete=False) as f:
            f.write("# Test Prompt\n\nThis is a test.")
            prompt_file = Path(f.name)
        
        try:
            manager = ContextManager(prompt_file)
            self.assertIsNotNone(manager.stable_prefix)
        finally:
            prompt_file.unlink()
    
    def test_context_summarization(self):
        """Test context summarization."""
        with tempfile.NamedTemporaryFile(mode='w', suffix='.md', delete=False) as f:
            f.write("# Task\n" + "x" * 10000)  # Large content
            prompt_file = Path(f.name)
        
        try:
            manager = ContextManager(prompt_file, max_context_size=1000)
            prompt = manager.get_prompt()
            
            # Should be summarized to fit within limit
            self.assertLess(len(prompt), 1100)  # Some margin for metadata
        finally:
            prompt_file.unlink()
    
    def test_error_tracking(self):
        """Test error feedback tracking."""
        with tempfile.NamedTemporaryFile(mode='w', suffix='.md', delete=False) as f:
            f.write("# Test")
            prompt_file = Path(f.name)
        
        try:
            manager = ContextManager(prompt_file)
            
            # Add some errors
            manager.add_error_feedback("Connection timeout")
            manager.add_error_feedback("API rate limit")
            
            # Check errors are tracked
            self.assertEqual(len(manager.error_history), 2)
            
            # Add more errors to test limit
            for i in range(10):
                manager.add_error_feedback(f"Error {i}")
            
            # Should keep only recent errors
            self.assertLessEqual(len(manager.error_history), 5)
        finally:
            prompt_file.unlink()


class TestRalphOrchestrator(unittest.TestCase):
    """Test main orchestrator."""
    
    @patch('ralph_orchestrator.orchestrator.ClaudeAdapter')
    @patch('ralph_orchestrator.orchestrator.QChatAdapter')
    @patch('ralph_orchestrator.orchestrator.GeminiAdapter')
    def test_orchestrator_initialization(self, mock_gemini, mock_qchat, mock_claude):
        """Test orchestrator initialization."""
        # Mock adapters
        mock_claude_instance = MagicMock()
        mock_claude_instance.available = True
        mock_claude.return_value = mock_claude_instance
        
        with tempfile.NamedTemporaryFile(mode='w', suffix='.md', delete=False) as f:
            f.write("# Test")
            prompt_file = f.name
        
        try:
            orchestrator = RalphOrchestrator(
                prompt_file_or_config=prompt_file,
                primary_tool="claude",
                max_iterations=10
            )
            
            self.assertEqual(orchestrator.max_iterations, 10)
            self.assertEqual(orchestrator.primary_tool, "claude")
            self.assertIsNotNone(orchestrator.metrics)
            self.assertIsNotNone(orchestrator.safety_guard)
        finally:
            Path(prompt_file).unlink()

    def test_orchestrator_auto_selects_available_adapter(self):
        """Test agent=auto selects an available adapter."""
        with tempfile.NamedTemporaryFile(mode='w', suffix='.md', delete=False) as f:
            f.write("# Test")
            prompt_file = f.name

        try:
            from ralph_orchestrator.main import RalphConfig, AgentType

            config = RalphConfig(agent=AgentType.AUTO, prompt_file=prompt_file, max_iterations=10)

            with patch.object(RalphOrchestrator, '_initialize_adapters') as mock_init:
                mock_init.return_value = {
                    'qchat': MagicMock(),
                    'acp': MagicMock(),
                }
                orchestrator = RalphOrchestrator(prompt_file_or_config=config)
                self.assertIn(orchestrator.primary_tool, ('qchat', 'acp'))
                self.assertIsNotNone(orchestrator.current_adapter)
        finally:
            Path(prompt_file).unlink()

    def test_orchestrator_q_alias_maps_to_qchat(self):
        """Test agent=q maps to qchat adapter key."""
        with tempfile.NamedTemporaryFile(mode='w', suffix='.md', delete=False) as f:
            f.write("# Test")
            prompt_file = f.name

        try:
            from ralph_orchestrator.main import RalphConfig, AgentType

            config = RalphConfig(agent=AgentType.Q, prompt_file=prompt_file, max_iterations=10)

            with patch.object(RalphOrchestrator, '_initialize_adapters') as mock_init:
                mock_init.return_value = {
                    'qchat': MagicMock(),
                }
                orchestrator = RalphOrchestrator(prompt_file_or_config=config)
                self.assertEqual(orchestrator.primary_tool, 'qchat')
                self.assertIsNotNone(orchestrator.current_adapter)
        finally:
            Path(prompt_file).unlink()
    
    # Task completion detection has been removed - orchestrator runs until limits


class TestIterationTelemetry(unittest.TestCase):
    """Test per-iteration telemetry capture in orchestrator."""

    @patch('ralph_orchestrator.orchestrator.ClaudeAdapter')
    @patch('ralph_orchestrator.orchestrator.QChatAdapter')
    @patch('ralph_orchestrator.orchestrator.GeminiAdapter')
    def test_orchestrator_has_iteration_stats(self, mock_gemini, mock_qchat, mock_claude):
        """Test orchestrator initializes iteration_stats."""
        mock_claude_instance = MagicMock()
        mock_claude_instance.available = True
        mock_claude.return_value = mock_claude_instance

        with tempfile.NamedTemporaryFile(mode='w', suffix='.md', delete=False) as f:
            f.write("# Test Task\n- [ ] TASK_COMPLETE")
            prompt_file = f.name

        try:
            orchestrator = RalphOrchestrator(
                prompt_file_or_config=prompt_file,
                primary_tool="claude",
                max_iterations=5
            )

            # Should have iteration_stats
            self.assertIsNotNone(orchestrator.iteration_stats)
            self.assertEqual(len(orchestrator.iteration_stats.iterations), 0)
        finally:
            Path(prompt_file).unlink()

    @patch('ralph_orchestrator.orchestrator.ClaudeAdapter')
    @patch('ralph_orchestrator.orchestrator.QChatAdapter')
    @patch('ralph_orchestrator.orchestrator.GeminiAdapter')
    def test_determine_trigger_reason_initial(self, mock_gemini, mock_qchat, mock_claude):
        """Test _determine_trigger_reason returns INITIAL for first iteration."""
        mock_claude_instance = MagicMock()
        mock_claude_instance.available = True
        mock_claude.return_value = mock_claude_instance

        with tempfile.NamedTemporaryFile(mode='w', suffix='.md', delete=False) as f:
            f.write("# Test Task")
            prompt_file = f.name

        try:
            orchestrator = RalphOrchestrator(
                prompt_file_or_config=prompt_file,
                primary_tool="claude",
            )

            reason = orchestrator._determine_trigger_reason()
            self.assertEqual(reason, "initial")
        finally:
            Path(prompt_file).unlink()

    @patch('ralph_orchestrator.orchestrator.ClaudeAdapter')
    @patch('ralph_orchestrator.orchestrator.QChatAdapter')
    @patch('ralph_orchestrator.orchestrator.GeminiAdapter')
    def test_determine_trigger_reason_task_incomplete(self, mock_gemini, mock_qchat, mock_claude):
        """Test _determine_trigger_reason returns TASK_INCOMPLETE after first iteration."""
        mock_claude_instance = MagicMock()
        mock_claude_instance.available = True
        mock_claude.return_value = mock_claude_instance

        with tempfile.NamedTemporaryFile(mode='w', suffix='.md', delete=False) as f:
            f.write("# Test Task")
            prompt_file = f.name

        try:
            orchestrator = RalphOrchestrator(
                prompt_file_or_config=prompt_file,
                primary_tool="claude",
            )

            # Simulate first iteration completed successfully
            orchestrator.metrics.iterations = 1
            orchestrator.metrics.successful_iterations = 1

            reason = orchestrator._determine_trigger_reason()
            self.assertEqual(reason, "task_incomplete")
        finally:
            Path(prompt_file).unlink()

    @patch('ralph_orchestrator.orchestrator.ClaudeAdapter')
    @patch('ralph_orchestrator.orchestrator.QChatAdapter')
    @patch('ralph_orchestrator.orchestrator.GeminiAdapter')
    def test_determine_trigger_reason_recovery(self, mock_gemini, mock_qchat, mock_claude):
        """Test _determine_trigger_reason returns RECOVERY after failures."""
        mock_claude_instance = MagicMock()
        mock_claude_instance.available = True
        mock_claude.return_value = mock_claude_instance

        with tempfile.NamedTemporaryFile(mode='w', suffix='.md', delete=False) as f:
            f.write("# Test Task")
            prompt_file = f.name

        try:
            orchestrator = RalphOrchestrator(
                prompt_file_or_config=prompt_file,
                primary_tool="claude",
            )

            # Simulate failures - all iterations failed
            orchestrator.metrics.iterations = 3
            orchestrator.metrics.successful_iterations = 0
            orchestrator.metrics.failed_iterations = 3

            reason = orchestrator._determine_trigger_reason()
            self.assertEqual(reason, "recovery")
        finally:
            Path(prompt_file).unlink()

    @patch('ralph_orchestrator.orchestrator.ClaudeAdapter')
    @patch('ralph_orchestrator.orchestrator.QChatAdapter')
    @patch('ralph_orchestrator.orchestrator.GeminiAdapter')
    def test_iteration_telemetry_disabled(self, mock_gemini, mock_qchat, mock_claude):
        """Test orchestrator with iteration_telemetry=False."""
        mock_claude_instance = MagicMock()
        mock_claude_instance.available = True
        mock_claude.return_value = mock_claude_instance

        with tempfile.NamedTemporaryFile(mode='w', suffix='.md', delete=False) as f:
            f.write("# Test Task")
            prompt_file = f.name

        try:
            orchestrator = RalphOrchestrator(
                prompt_file_or_config=prompt_file,
                primary_tool="claude",
                iteration_telemetry=False,
            )

            # iteration_stats should be None when telemetry disabled
            self.assertIsNone(orchestrator.iteration_stats)
        finally:
            Path(prompt_file).unlink()

    @patch('ralph_orchestrator.orchestrator.ClaudeAdapter')
    @patch('ralph_orchestrator.orchestrator.QChatAdapter')
    @patch('ralph_orchestrator.orchestrator.GeminiAdapter')
    def test_custom_output_preview_length(self, mock_gemini, mock_qchat, mock_claude):
        """Test orchestrator with custom output_preview_length."""
        mock_claude_instance = MagicMock()
        mock_claude_instance.available = True
        mock_claude.return_value = mock_claude_instance

        with tempfile.NamedTemporaryFile(mode='w', suffix='.md', delete=False) as f:
            f.write("# Test Task")
            prompt_file = f.name

        try:
            orchestrator = RalphOrchestrator(
                prompt_file_or_config=prompt_file,
                primary_tool="claude",
                output_preview_length=200,
            )

            self.assertEqual(orchestrator.output_preview_length, 200)
            self.assertIsNotNone(orchestrator.iteration_stats)
            self.assertEqual(orchestrator.iteration_stats.max_preview_length, 200)
        finally:
            Path(prompt_file).unlink()


class TestRateLimitHandling(unittest.TestCase):
    """Test rate limit handling in orchestrator."""

    @patch('ralph_orchestrator.orchestrator.ClaudeAdapter')
    @patch('ralph_orchestrator.orchestrator.QChatAdapter')
    @patch('ralph_orchestrator.orchestrator.GeminiAdapter')
    def test_handle_rate_limit_with_retry_after(self, mock_gemini, mock_qchat, mock_claude):
        """Test _handle_rate_limit processes retry_after correctly."""
        mock_claude_instance = MagicMock()
        mock_claude_instance.available = True
        mock_claude.return_value = mock_claude_instance

        with tempfile.NamedTemporaryFile(mode='w', suffix='.md', delete=False) as f:
            f.write("# Test Task")
            prompt_file = f.name

        try:
            orchestrator = RalphOrchestrator(
                prompt_file_or_config=prompt_file,
                primary_tool="claude",
            )

            # Create a rate limited response with retry_after in the past
            retry_after = datetime.now() - timedelta(seconds=10)
            response = ToolResponse(
                success=False,
                output="",
                error="Rate limit exceeded",
                rate_limited=True,
                retry_after=retry_after
            )

            # Run the handler - should not wait since reset time passed
            async def run_test():
                await orchestrator._handle_rate_limit(response)

            asyncio.run(run_test())

            # Should have printed info about reset time passed
            # (No exception means success)
        finally:
            Path(prompt_file).unlink()

    @patch('ralph_orchestrator.orchestrator.ClaudeAdapter')
    @patch('ralph_orchestrator.orchestrator.QChatAdapter')
    @patch('ralph_orchestrator.orchestrator.GeminiAdapter')
    def test_handle_rate_limit_without_retry_after(self, mock_gemini, mock_qchat, mock_claude):
        """Test _handle_rate_limit uses default backoff when no retry_after."""
        mock_claude_instance = MagicMock()
        mock_claude_instance.available = True
        mock_claude.return_value = mock_claude_instance

        with tempfile.NamedTemporaryFile(mode='w', suffix='.md', delete=False) as f:
            f.write("# Test Task")
            prompt_file = f.name

        try:
            orchestrator = RalphOrchestrator(
                prompt_file_or_config=prompt_file,
                primary_tool="claude",
            )

            # Create a rate limited response without retry_after
            response = ToolResponse(
                success=False,
                output="",
                error="Rate limit exceeded",
                rate_limited=True,
                retry_after=None
            )

            # Mock asyncio.sleep to avoid waiting
            async def run_test():
                with patch('asyncio.sleep', new_callable=AsyncMock) as mock_sleep:
                    await orchestrator._handle_rate_limit(response)
                    # Should have called sleep with default 60 seconds
                    mock_sleep.assert_called_once_with(60)

            asyncio.run(run_test())
        finally:
            Path(prompt_file).unlink()


@pytest.mark.asyncio
class TestRateLimitCancelledError:
    """Test CancelledError handling in rate limit wait."""

    @patch('ralph_orchestrator.orchestrator.ClaudeAdapter')
    @patch('ralph_orchestrator.orchestrator.QChatAdapter')
    @patch('ralph_orchestrator.orchestrator.GeminiAdapter')
    async def test_handle_rate_limit_catches_cancelled_error(self, mock_gemini, mock_qchat, mock_claude):
        """Test that _handle_rate_limit catches CancelledError during wait."""
        mock_claude_instance = MagicMock()
        mock_claude_instance.available = True
        mock_claude.return_value = mock_claude_instance

        with tempfile.NamedTemporaryFile(mode='w', suffix='.md', delete=False) as f:
            f.write("# Test Task")
            prompt_file = f.name

        try:
            orchestrator = RalphOrchestrator(
                prompt_file_or_config=prompt_file,
                primary_tool="claude",
            )

            # Create a rate limited response with future retry_after
            retry_after = datetime.now() + timedelta(seconds=100)
            response = ToolResponse(
                success=False,
                output="",
                error="Rate limit exceeded",
                rate_limited=True,
                retry_after=retry_after
            )

            # Mock asyncio.sleep to raise CancelledError
            async def mock_sleep_raises(*args, **kwargs):
                raise asyncio.CancelledError()

            with patch('asyncio.sleep', side_effect=mock_sleep_raises):
                # Should not raise - CancelledError should be caught
                await orchestrator._handle_rate_limit(response)
                # If we get here without exception, test passes
        finally:
            Path(prompt_file).unlink()

    @patch('ralph_orchestrator.orchestrator.ClaudeAdapter')
    @patch('ralph_orchestrator.orchestrator.QChatAdapter')
    @patch('ralph_orchestrator.orchestrator.GeminiAdapter')
    async def test_handle_rate_limit_default_backoff_catches_cancelled_error(self, mock_gemini, mock_qchat, mock_claude):
        """Test that default backoff in _handle_rate_limit catches CancelledError."""
        mock_claude_instance = MagicMock()
        mock_claude_instance.available = True
        mock_claude.return_value = mock_claude_instance

        with tempfile.NamedTemporaryFile(mode='w', suffix='.md', delete=False) as f:
            f.write("# Test Task")
            prompt_file = f.name

        try:
            orchestrator = RalphOrchestrator(
                prompt_file_or_config=prompt_file,
                primary_tool="claude",
            )

            # Create a rate limited response without retry_after
            response = ToolResponse(
                success=False,
                output="",
                error="Rate limit exceeded",
                rate_limited=True,
                retry_after=None
            )

            # Mock asyncio.sleep to raise CancelledError
            async def mock_sleep_raises(*args, **kwargs):
                raise asyncio.CancelledError()

            with patch('asyncio.sleep', side_effect=mock_sleep_raises):
                # Should not raise - CancelledError should be caught
                await orchestrator._handle_rate_limit(response)
                # If we get here without exception, test passes
        finally:
            Path(prompt_file).unlink()


class TestRunMethodExceptionHandling(unittest.TestCase):
    """Test exception handling in the run() method."""

    @patch('ralph_orchestrator.orchestrator.ClaudeAdapter')
    @patch('ralph_orchestrator.orchestrator.QChatAdapter')
    @patch('ralph_orchestrator.orchestrator.GeminiAdapter')
    def test_run_catches_cancelled_error(self, mock_gemini, mock_qchat, mock_claude):
        """Test that run() catches CancelledError from async generator cleanup."""
        mock_claude_instance = MagicMock()
        mock_claude_instance.available = True
        mock_claude.return_value = mock_claude_instance

        with tempfile.NamedTemporaryFile(mode='w', suffix='.md', delete=False) as f:
            f.write("# Test Task")
            prompt_file = f.name

        try:
            orchestrator = RalphOrchestrator(
                prompt_file_or_config=prompt_file,
                primary_tool="claude",
            )

            # Mock arun to raise CancelledError
            async def mock_arun_raises():
                raise asyncio.CancelledError()

            with patch.object(orchestrator, 'arun', mock_arun_raises):
                # Should not raise - CancelledError should be caught
                orchestrator.run()
                # If we get here without exception, test passes
        finally:
            Path(prompt_file).unlink()

    @patch('ralph_orchestrator.orchestrator.ClaudeAdapter')
    @patch('ralph_orchestrator.orchestrator.QChatAdapter')
    @patch('ralph_orchestrator.orchestrator.GeminiAdapter')
    def test_run_catches_cancel_scope_runtime_error(self, mock_gemini, mock_qchat, mock_claude):
        """Test that run() catches RuntimeError from anyio cancel scope."""
        mock_claude_instance = MagicMock()
        mock_claude_instance.available = True
        mock_claude.return_value = mock_claude_instance

        with tempfile.NamedTemporaryFile(mode='w', suffix='.md', delete=False) as f:
            f.write("# Test Task")
            prompt_file = f.name

        try:
            orchestrator = RalphOrchestrator(
                prompt_file_or_config=prompt_file,
                primary_tool="claude",
            )

            # Mock arun to raise RuntimeError with cancel scope message
            async def mock_arun_raises():
                raise RuntimeError("Attempted to exit cancel scope in a different task")

            with patch.object(orchestrator, 'arun', mock_arun_raises):
                # Should not raise - cancel scope RuntimeError should be caught
                orchestrator.run()
                # If we get here without exception, test passes
        finally:
            Path(prompt_file).unlink()

    @patch('ralph_orchestrator.orchestrator.ClaudeAdapter')
    @patch('ralph_orchestrator.orchestrator.QChatAdapter')
    @patch('ralph_orchestrator.orchestrator.GeminiAdapter')
    def test_run_reraises_other_runtime_errors(self, mock_gemini, mock_qchat, mock_claude):
        """Test that run() handles other RuntimeErrors by trying alternate loop."""
        mock_claude_instance = MagicMock()
        mock_claude_instance.available = True
        mock_claude.return_value = mock_claude_instance

        with tempfile.NamedTemporaryFile(mode='w', suffix='.md', delete=False) as f:
            f.write("# Test Task")
            prompt_file = f.name

        try:
            orchestrator = RalphOrchestrator(
                prompt_file_or_config=prompt_file,
                primary_tool="claude",
            )

            # Track calls to arun
            call_count = 0

            async def mock_arun():
                nonlocal call_count
                call_count += 1
                if call_count == 1:
                    # First call - simulate "no running loop" scenario
                    raise RuntimeError("no running event loop")
                # Second call completes normally
                return

            with patch.object(orchestrator, 'arun', mock_arun):
                with patch('asyncio.get_event_loop') as mock_get_loop:
                    mock_loop = MagicMock()
                    mock_loop.run_until_complete = MagicMock(return_value=None)
                    mock_get_loop.return_value = mock_loop
                    
                    orchestrator.run()
                    
                    # Should have tried to use existing loop
                    mock_get_loop.assert_called_once()
        finally:
            Path(prompt_file).unlink()


if __name__ == "__main__":
    unittest.main()
