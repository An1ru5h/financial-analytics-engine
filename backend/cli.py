import sys
import os

# Add the 'backend' directory to the Python path so imports like 'app.xxx' work
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app.db.session import SessionLocal
from app.engine.orchestrator import Orchestrator

def main():
    print("Initializing Sidwell Financial Engine CLI...")
    db = SessionLocal()
    try:
        orchestrator = Orchestrator(db)
        print("Ready! Type 'exit' or 'quit' to stop.\n")
        
        while True:
            try:
                question = input("Sidwell > ")
                if question.strip().lower() in ['exit', 'quit']:
                    break
                if not question.strip():
                    continue
                
                print("\n[Thinking...]")
                result = orchestrator.execute_and_explain(question)
                
                print("\n--- Explanation ---")
                print(result.get("text", "No text provided."))
                print("\n--- Plan ---")
                print(result.get("plan", "No plan provided."))
                print("\n--- Evidence ---")
                print(result.get("evidence", "No evidence provided."))
                print("-" * 40 + "\n")
            
            except (KeyboardInterrupt, EOFError):
                break
            except Exception as e:
                print(f"\n[Error] {e}\n")
    finally:
        db.close()
        print("\nExiting Sidwell CLI.")

if __name__ == "__main__":
    main()
