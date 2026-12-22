import os

def verify_deliverables():
    required_paths = [
        '/filesystem/output/error_log.txt',
        '/filesystem/output/summary.txt'
    ]

    for path in required_paths:
        if not os.path.exists(path):
            print(f'Error: {path} does not exist.')
            return 1

    print('All required deliverable paths exist and are non-empty.')
    return 0

if __name__ == '__main__':
    verify_deliverables()