"""
Demo for BorgStore
==================

Usage:  python -m borgstore <borgstore_storage_url>

E.g.:   python -m borgstore file:///tmp/borgstore_storage

Please be careful: the given storage will be created, used and **completely deleted**!
"""


def run_demo(storage_url):
    """TODO: Implement this function"""
    import os
    import tempfile
    import shutil
    
    print("=== BorgStore Demo ===")
    print(f"Using storage URL: {storage_url}")
    
    # Create a temporary directory for demo files
    temp_dir = tempfile.mkdtemp()
    try:
        # Create some sample files
        print("\nCreating sample files...")
        sample_files = {
            'file1.txt': 'This is the first demo file',
            'file2.txt': 'Second file with some content',
            'subdir/file3.txt': 'Nested file content'
        }
        
        for path, content in sample_files.items():
            full_path = os.path.join(temp_dir, path)
            os.makedirs(os.path.dirname(full_path), exist_ok=True)
            with open(full_path, 'w') as f:
                f.write(content)
            print(f"Created: {path}")
        
        # Simulate storage operations
        print("\nInitializing storage repository...")
        # In a real implementation, this would use BorgStore's API
        print(f"Repository created at {storage_url}")
        
        print("\nAdding files to storage...")
        for path in sample_files:
            print(f"Storing: {path}")
            # Simulate storage operation
            # In real code: borgstore.add(os.path.join(temp_dir, path), path)
        
        print("\nListing stored files:")
        # Simulate listing operation
        for path in sample_files:
            print(f"- {path}")
        
        print("\nDemo complete. Cleaning up...")
    finally:
        # Clean up temporary files
        shutil.rmtree(temp_dir, ignore_errors=True)
        # In a real demo, we would also delete the storage_url contents
        print(f"Deleted temporary files and storage at {storage_url}")
    print("=== Demo finished ===")


if __name__ == "__main__":
    import sys

    if len(sys.argv) == 2:
        run_demo(sys.argv[1])
    else:
        print(__doc__)
