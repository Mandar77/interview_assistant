# backend/tests/run_all_tests.py
"""
Master Test Runner
Runs all test suites and generates comprehensive report
"""

import subprocess
import sys
import time
import json
import requests  # <-- THIS WAS MISSING!
from pathlib import Path
from datetime import datetime


class Colors:
    HEADER = '\033[95m'
    OKBLUE = '\033[94m'
    OKCYAN = '\033[96m'
    OKGREEN = '\033[92m'
    WARNING = '\033[93m'
    FAIL = '\033[91m'
    ENDC = '\033[0m'
    BOLD = '\033[1m'


class TestSuite:
    """Represents a test suite."""
    def __init__(self, name: str, script: str, timeout: int = 300):
        self.name = name
        self.script = script
        self.timeout = timeout
        self.passed = False
        self.execution_time = 0
        self.output = ""
        self.error = ""


class MasterTestRunner:
    """Runs all test suites and generates reports."""
    
    def __init__(self):
        # The suites CI runs. These need nothing: no server, no Ollama, no
        # Judge0. This list was missing almost all of them, so a green run
        # of this script meant far less than it looked like.
        self.suites = [
            TestSuite("Platform E2E (Phases 9-13)", "test_platform_e2e.py", 240),
            TestSuite("Provider contracts", "test_providers.py", 180),
            TestSuite("Authorization", "test_authorization.py", 120),
            TestSuite("Repository contract", "test_sql_repository.py", 120),
            TestSuite("SSRF guards", "test_ssrf.py", 120),
            TestSuite("Password hashing", "test_password_hashing.py", 180),
            TestSuite("Prompt injection", "test_prompt_injection.py", 120),
            TestSuite("WebSocket admission", "test_websocket_guard.py", 120),
            TestSuite("Path traversal", "test_path_traversal.py", 120),
            TestSuite("Bounded concurrency", "test_concurrency.py", 180),
            TestSuite("Attempt timing and autosave", "test_attempt_timing.py", 180),
            TestSuite("Integrity scoring", "test_suspicion.py", 120),
            TestSuite("Defence questions", "test_defence.py", 120),
            TestSuite("Grounded grading", "test_grounding.py", 120),
            TestSuite("Assistant modes and attribution", "test_assistant.py", 180),
            TestSuite("Recruiter routes", "test_recruiter_routes.py", 120),
            TestSuite("Expiry sweep", "test_expiry_sweep.py", 120),
            TestSuite("Starter templates", "test_starter_templates.py", 120),
            TestSuite("Candidate attribution", "test_candidate_attribution.py", 120),
            TestSuite("Submission similarity", "test_similarity.py", 180),
            TestSuite("Defence stage", "test_attempt_defence.py", 180),
            TestSuite("Cohort standing", "test_cohort_benchmark.py", 180),
            TestSuite("Employer analytics", "test_insights.py", 180),
            TestSuite("Scorecards", "test_scorecards.py", 180),
            TestSuite("Question bank", "test_question_bank.py", 180),
            TestSuite("Blind review", "test_blind_review.py", 180),
            TestSuite("Audit log", "test_audit_log.py", 180),
            TestSuite("Assessment PATCH", "test_assessment_patch.py", 180),
            TestSuite("Org invites", "test_org_invites.py", 180),
            TestSuite("Rate limiting", "test_rate_limit.py", 120),
            TestSuite("Readiness probe", "test_readiness.py", 180),
            TestSuite("Data retention", "test_retention.py", 180),
            TestSuite("Settings reachability", "test_settings_reachability.py", 180),
            TestSuite("Object store", "test_object_store.py", 180),
            TestSuite("Storage preflight", "test_preflight_storage.py", 120),
            TestSuite("Practice history", "test_practice_history.py", 180),
            TestSuite("Answer recordings", "test_answer_recordings.py", 240),
            TestSuite("Assignment invites", "test_assignment_invites.py", 180),
            TestSuite("Atomic write", "test_atomic_write.py", 120),
            TestSuite("ATS outbound", "test_ats_outbound.py", 120),
            TestSuite("Candidate schedule", "test_candidate_schedule.py", 120),
        ]

        # Integration scripts that drive a LIVE stack. They are not in CI
        # and are skipped here unless the services they need are actually
        # up, because a suite that fails for want of a server teaches
        # nobody anything and trains people to ignore red.
        self.live_suites = [
            TestSuite("E2E Interview Flows (live)", "test_e2e_interview_flow.py", 180),
            TestSuite("Backend Integration (live)", "test_integration_complete.py", 300),
            TestSuite("Code Execution (live)", "test_code_execution.py", 60),
            TestSuite("Data consistency (live)", "test_data_consistency.py", 180),
            TestSuite("Full OA flow (live)", "test_full_oa_flow.py", 180),
            TestSuite("Question streaming (live)", "test_question_stream.py", 180),
            TestSuite("Stress scenarios (live)", "test_stress_scenarios.py", 300),
            TestSuite("WebSocket streaming (live)", "test_websocket_stream.py", 180),
        ]
        self.start_time = None
        self.end_time = None
    
    def run_suite(self, suite: TestSuite) -> bool:
        """Run a single test suite."""
        print(f"\n{Colors.BOLD}{'='*80}{Colors.ENDC}")
        print(f"{Colors.BOLD}Running: {suite.name}{Colors.ENDC}")
        print(f"{Colors.BOLD}{'='*80}{Colors.ENDC}\n")
        
        start = time.time()
        
        try:
            result = subprocess.run(
                [sys.executable, suite.script],
                cwd=Path(__file__).parent,
                capture_output=True,
                text=True,
                timeout=suite.timeout
            )
            
            suite.execution_time = time.time() - start
            suite.output = result.stdout
            suite.error = result.stderr

            # Exit 0 is not evidence a suite ran. An EMPTY python file exits
            # 0, and two of them were listed here and reported green for as
            # long as this runner has existed. A suite must say what it did.
            ran_something = "RESULTS:" in (result.stdout or "")
            suite.passed = result.returncode == 0 and ran_something
            if result.returncode == 0 and not ran_something:
                suite.error = (
                    (suite.error or "")
                    + " The script exited 0 but reported no RESULTS line, so it"
                      " ran no assertions. Treating that as a failure: a suite"
                      " that proves nothing must not read as green."
                )
            
            # Print output
            print(suite.output)
            
            if suite.error:
                print(f"\n{Colors.WARNING}Stderr:{Colors.ENDC}")
                print(suite.error)
            
            if suite.passed:
                print(f"\n{Colors.OKGREEN}[OK] {suite.name} PASSED{Colors.ENDC} ({suite.execution_time:.2f}s)")
            else:
                print(f"\n{Colors.FAIL}[FAIL] {suite.name} FAILED{Colors.ENDC} ({suite.execution_time:.2f}s)")
            
            return suite.passed
            
        except subprocess.TimeoutExpired:
            suite.execution_time = suite.timeout
            suite.passed = False
            suite.error = f"Test suite timed out after {suite.timeout}s"
            print(f"\n{Colors.FAIL}[FAIL] {suite.name} TIMEOUT{Colors.ENDC}")
            return False
            
        except Exception as e:
            suite.execution_time = time.time() - start
            suite.passed = False
            suite.error = str(e)
            print(f"\n{Colors.FAIL}[FAIL] {suite.name} ERROR: {e}{Colors.ENDC}")
            return False
    
    def run_all(self, skip_load_tests: bool = False):
        """Run all test suites."""
        self.start_time = time.time()
        
        print("\n")
        print(f"{Colors.BOLD}{'='*40}{Colors.ENDC}")
        print(f"{Colors.BOLD}MASTER TEST RUNNER - COMPLETE VALIDATION SUITE{Colors.ENDC}")
        print(f"{Colors.BOLD}{'='*40}{Colors.ENDC}")
        print(f"\nStarted: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        print(f"Total suites: {len(self.suites)}")
        
        if skip_load_tests:
            print(f"{Colors.WARNING}[WARN]  Skipping load tests (--skip-load flag){Colors.ENDC}")
            self.suites = [s for s in self.suites if "Load" not in s.name]

        # The live-stack scripts run only when there is a stack. Skipping
        # them loudly beats failing them: a suite that goes red because
        # nobody started a server teaches nothing and trains people to
        # ignore red, which is how the two empty suites in this list went
        # unnoticed for so long.
        if _backend_is_up():
            print(f"{Colors.OKGREEN}[OK] Backend reachable - including the live suites{Colors.ENDC}")
            self.suites = self.suites + self.live_suites
        else:
            print(
                f"{Colors.WARNING}[SKIP] No backend on localhost:8000, so "
                f"{len(self.live_suites)} live-stack suites are skipped. "
                f"They are not in CI either; start the stack to run them.{Colors.ENDC}"
            )
        
        print("\n")
        
        # Run each suite
        for suite in self.suites:
            self.run_suite(suite)
            time.sleep(2)  # Brief pause between suites
        
        self.end_time = time.time()
        
        # Generate summary
        self.print_summary()
        
        # Generate report
        self.generate_report()
        
        # Return overall success
        return all(suite.passed for suite in self.suites)
    
    def print_summary(self):
        """Print comprehensive summary."""
        print("\n")
        print(f"{Colors.BOLD}{'='*80}{Colors.ENDC}")
        print(f"{Colors.BOLD}MASTER TEST SUMMARY{Colors.ENDC}")
        print(f"{Colors.BOLD}{'='*80}{Colors.ENDC}\n")
        
        total_time = self.end_time - self.start_time
        passed_count = sum(1 for s in self.suites if s.passed)
        failed_count = len(self.suites) - passed_count
        
        print(f"Total execution time: {total_time:.2f}s ({total_time/60:.1f} minutes)")
        print(f"\n{Colors.OKGREEN}Passed: {passed_count}/{len(self.suites)}{Colors.ENDC}")
        print(f"{Colors.FAIL}Failed: {failed_count}/{len(self.suites)}{Colors.ENDC}")
        
        print(f"\n{Colors.BOLD}Suite Breakdown:{Colors.ENDC}")
        print(f"{'Suite':<35} {'Status':<15} {'Time':<10}")
        print("-" * 65)
        
        for suite in self.suites:
            status = f"{Colors.OKGREEN}[OK] PASSED{Colors.ENDC}" if suite.passed else f"{Colors.FAIL}[FAIL] FAILED{Colors.ENDC}"
            print(f"{suite.name:<35} {status:<24} {suite.execution_time:>6.2f}s")
        
        # Overall status
        print("\n" + "="*80)
        if all(suite.passed for suite in self.suites):
            print(f"{Colors.OKGREEN}{Colors.BOLD} ALL TESTS PASSED - READY FOR DEPLOYMENT [DONE]{Colors.ENDC}")
        else:
            print(f"{Colors.FAIL}{Colors.BOLD}[FAIL] SOME TESTS FAILED - FIX BEFORE DEPLOYMENT{Colors.ENDC}")
            
            failed_suites = [s for s in self.suites if not s.passed]
            print(f"\n{Colors.FAIL}Failed suites:{Colors.ENDC}")
            for suite in failed_suites:
                print(f"  - {suite.name}")
                if suite.error:
                    print(f"    Error: {suite.error[:100]}")
        
        print("="*80 + "\n")
    
    def generate_report(self):
        """Generate detailed JSON report."""
        report_dir = Path("test_results")
        report_dir.mkdir(exist_ok=True)
        
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        report_path = report_dir / f"test_report_{timestamp}.json"
        
        report = {
            "timestamp": datetime.now().isoformat(),
            "total_time": self.end_time - self.start_time,
            "summary": {
                "total_suites": len(self.suites),
                "passed": sum(1 for s in self.suites if s.passed),
                "failed": sum(1 for s in self.suites if not s.passed),
                "overall_pass": all(s.passed for s in self.suites)
            },
            "suites": [
                {
                    "name": s.name,
                    "script": s.script,
                    "passed": s.passed,
                    "execution_time": s.execution_time,
                    "error": s.error if not s.passed else None
                }
                for s in self.suites
            ]
        }
        
        with open(report_path, 'w') as f:
            json.dump(report, f, indent=2)
        
        print(f"[REPORT] Detailed report saved: {report_path}\n")
        
        # Also save summary to latest.json for easy access
        latest_path = report_dir / "latest.json"
        with open(latest_path, 'w') as f:
            json.dump(report, f, indent=2)


def _backend_is_up() -> bool:
    """Is there a server to run the live suites against?"""
    try:
        return requests.get("http://localhost:8000/health", timeout=3).status_code == 200
    except Exception:  # noqa: BLE001
        return False


def check_prerequisites():
    """Check if all prerequisites are met."""
    print(f"\n{Colors.BOLD}Checking Prerequisites...{Colors.ENDC}\n")
    
    checks = []
    
    # Check backend is running
    try:
        response = requests.get("http://localhost:8000/health", timeout=5)
        if response.status_code == 200:
            checks.append(("Backend API", True, ""))
        else:
            checks.append(("Backend API", False, f"HTTP {response.status_code}"))
    except Exception as e:
        checks.append(("Backend API", False, str(e)))
    
    # Check Ollama
    try:
        response = requests.get("http://localhost:11434/api/tags", timeout=5)
        checks.append(("Ollama LLM", response.status_code == 200, ""))
    except:
        checks.append(("Ollama LLM", False, "Not running"))
    
    # Check Judge0
    try:
        response = requests.get("http://localhost:2358/about", timeout=5)
        checks.append(("Judge0", response.status_code == 200, ""))
    except:
        checks.append(("Judge0", False, "Not running"))
    
    # Print results
    all_passed = True
    for name, passed, error in checks:
        status = f"{Colors.OKGREEN}[OK]{Colors.ENDC}" if passed else f"{Colors.FAIL}[FAIL]{Colors.ENDC}"
        print(f"  {status} {name:<20} {error}")
        if not passed:
            all_passed = False
    
    if not all_passed:
        print(f"\n{Colors.FAIL}[FAIL] Prerequisites not met. Start required services:{Colors.ENDC}")
        print("   1. Backend: python app.py")
        print("   2. Ollama: ollama serve")
        print("   3. Judge0: docker-compose -f docker-compose.judge0.yml up -d")
        return False
    
    print(f"\n{Colors.OKGREEN}[OK] All prerequisites met{Colors.ENDC}\n")
    return True


if __name__ == "__main__":
    import argparse
    
    parser = argparse.ArgumentParser(description="Run complete test suite")
    parser.add_argument("--skip-load", action="store_true", help="Skip load/performance tests")
    parser.add_argument("--quick", action="store_true", help="Run only essential tests")
    args = parser.parse_args()
    
    # Report on the live stack, but do NOT gate on it.
    #
    # This used to exit(1) when no backend, Ollama or Judge0 was running,
    # which refused to run sixteen suites that need none of them. Combined
    # with the crash on Windows (emoji the console cannot encode) the script
    # was effectively unrunnable on a developer's machine, which is how two
    # EMPTY suites sat in its list reporting green.
    #
    # The live suites are added by run_all() only when a backend answers.
    check_prerequisites()

    # Run tests
    runner = MasterTestRunner()
    
    if args.quick:
        print(f"{Colors.WARNING}Running QUICK mode (essential tests only){Colors.ENDC}")
        runner.suites = runner.suites[:3]  # Only first 3 suites
    
    success = runner.run_all(skip_load_tests=args.skip_load or args.quick)
    
    sys.exit(0 if success else 1)