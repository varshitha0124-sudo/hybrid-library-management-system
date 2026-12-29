from datetime import date, timedelta
from src.database import get_connection
# 1. Add a new book
def add_book(title, author, copies):
    if not title.strip() or not author.strip():
        print("Title and author are required.")
        return

    if copies <= 0:
        print("Copies must be greater than zero.")
        return

    with get_connection() as connection:
        connection.execute("""
            INSERT INTO books
            (title, author, total_copies, available_copies)
            VALUES (?, ?, ?, ?)
        """, (title, author, copies, copies))

    print("Book added successfully!")


# 2. View all books
def view_books():

    with get_connection() as connection:
        books = connection.execute(
            "SELECT * FROM books ORDER BY book_id"
        ).fetchall()

    if not books:
        print("No books available.")
        return

    print("\n--- BOOK LIST ---")

    for book in books:
        print(
            f"ID: {book['book_id']} | "
            f"Title: {book['title']} | "
            f"Author: {book['author']} | "
            f"Available: {book['available_copies']}/"
            f"{book['total_copies']}"
        )
# 3. Search for a book
def search_book(keyword):

    with get_connection() as connection:
        books = connection.execute("""
            SELECT * FROM books
            WHERE title LIKE ? OR author LIKE ?
            ORDER BY book_id
        """, (f"%{keyword}%", f"%{keyword}%")).fetchall()

    if not books:
        print("No matching books found.")
        return

    print("\n--- SEARCH RESULTS ---")

    for book in books:
        print(
            f"ID: {book['book_id']} | "
            f"Title: {book['title']} | "
            f"Author: {book['author']} | "
            f"Available: {book['available_copies']}"
        )
# 4. Register a student
def register_student(name, email):

    if not name.strip():
        print("Student name is required.")
        return

    with get_connection() as connection:
        connection.execute("""
            INSERT INTO students (name, email)
            VALUES (?, ?)
        """, (name, email))

    print("Student registered successfully!")


# 5. View all students
def view_students():

    with get_connection() as connection:
        students = connection.execute(
            "SELECT * FROM students ORDER BY student_id"
        ).fetchall()

    if not students:
        print("No students registered.")
        return

    print("\n--- STUDENT LIST ---")

    for student in students:
        print(
            f"ID: {student['student_id']} | "
            f"Name: {student['name']} | "
            f"Email: {student['email'] or 'N/A'}"
        )
# 6. Issue a book to a student



def issue_book(book_id, student_id):

    with get_connection() as connection:

        book = connection.execute(
            "SELECT * FROM books WHERE book_id = ?",
            (book_id,)
        ).fetchone()

        student = connection.execute(
            "SELECT * FROM students WHERE student_id = ?",
            (student_id,)
        ).fetchone()

        if book is None:
            print("Book not found.")
            return

        if student is None:
            print("Student not found.")
            return

        if book["available_copies"] <= 0:
            print("Book is currently unavailable.")
            return

        existing_issue = connection.execute("""
            SELECT 1 FROM transactions
            WHERE book_id = ? AND student_id = ? AND status = 'Issued'
            LIMIT 1
        """, (book_id, student_id)).fetchone()

        if existing_issue:
            print("This student has already borrowed this book.")
            return

        today = date.today().isoformat()
        due_date = (date.today() + timedelta(days=21)).isoformat()

        connection.execute("""
            INSERT INTO transactions
            (book_id, student_id, issue_date, due_date, status)
            VALUES (?, ?, ?, ?, 'Issued')
        """, (book_id, student_id, today, due_date))

        connection.execute("""
            UPDATE books
            SET available_copies = available_copies - 1
            WHERE book_id = ?
        """, (book_id,))

    print("Book issued successfully!")
# 7. Return a book
def return_book(transaction_id):

    with get_connection() as connection:

        transaction = connection.execute("""
            SELECT * FROM transactions
            WHERE transaction_id = ? AND status = 'Issued'
        """, (transaction_id,)).fetchone()

        if transaction is None:
            print("Active issue record not found.")
            return

        today = date.today().isoformat()

        connection.execute("""
            UPDATE transactions
            SET return_date = ?, status = 'Returned'
            WHERE transaction_id = ?
        """, (today, transaction_id))

        connection.execute("""
            UPDATE books
            SET available_copies = available_copies + 1
            WHERE book_id = ?
        """, (transaction["book_id"],))

    print("Book returned successfully!")

# 8. View all transactions
def view_transactions():

    with get_connection() as connection:
        records = connection.execute("""
            SELECT
                transactions.transaction_id,
                books.title,
                students.name,
                transactions.issue_date,
                transactions.return_date,
                transactions.status
            FROM transactions
            JOIN books
                ON transactions.book_id = books.book_id
            JOIN students
                ON transactions.student_id = students.student_id
            ORDER BY transactions.transaction_id
        """).fetchall()

    if not records:
        print("No transaction records found.")
        return

    print("\n--- TRANSACTION HISTORY ---")

    for record in records:
        print(
            f"Transaction ID: {record['transaction_id']} | "
            f"Book: {record['title']} | "
            f"Student: {record['name']} | "
            f"Issue Date: {record['issue_date']} | "
            f"Return Date: {record['return_date'] or 'Pending'} | "
            f"Status: {record['status']}"
        )
# 9. Delete a book
def delete_book(book_id):

    with get_connection() as connection:

        book = connection.execute(
            "SELECT * FROM books WHERE book_id = ?",
            (book_id,)
        ).fetchone()

        if book is None:
            print("Book not found.")
            return

        # Check whether the book has transaction history
        transaction = connection.execute(
            "SELECT 1 FROM transactions WHERE book_id = ? LIMIT 1",
            (book_id,)
        ).fetchone()

        if transaction is not None:
            print("Cannot delete: This book has transaction history.")
            return

        if book["available_copies"] != book["total_copies"]:
            print("Cannot delete: Some copies are currently issued.")
            return

        connection.execute(
            "DELETE FROM books WHERE book_id = ?",
            (book_id,)
        )

    print("Book deleted successfully!")
