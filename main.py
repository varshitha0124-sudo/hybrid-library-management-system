from src.database import initialize_database

from src.library import (
    add_book,
    view_books,
    search_book,
    register_student,
    view_students,
    issue_book,
    return_book,
    view_transactions,
    delete_book
)


def main():

    initialize_database()

    while True:

        print("\n===== LIBRARY MANAGEMENT SYSTEM =====")
        print("1. Add Book")
        print("2. View Books")
        print("3. Search Book")
        print("4. Register Student")
        print("5. View Students")
        print("6. Issue Book")
        print("7. Return Book")
        print("8. View Transactions")
        print("9. Delete Book")
        print("0. Exit")

        choice = input("\nEnter your choice: ").strip()
        print("You entered:",repr(choice))

        try:

            if choice == "1":
                title = input("Enter book title: ")
                author = input("Enter author name: ")
                copies = int(input("Enter number of copies: "))
                add_book(title, author, copies)

            elif choice == "2":
                view_books()

            elif choice == "3":
                keyword = input("Enter book title or author: ")
                search_book(keyword)

            elif choice == "4":
                name = input("Enter student name: ")
                email = input("Enter email: ")
                register_student(name, email)

            elif choice == "5":
                print("Calling student function...")
                view_students()
                print("Student function executed successfully.")

            elif choice == "6":
                book_id = int(input("Enter book ID: "))
                student_id = int(input("Enter student ID: "))
                issue_book(book_id, student_id)

            elif choice == "7":
                transaction_id = int(input("Enter transaction ID: "))
                return_book(transaction_id)

            elif choice == "8":
                view_transactions()

            elif choice == "9":
                book_id = int(input("Enter book ID: "))
                delete_book(book_id)

            elif choice == "0":
                print("Thank you for using the Library System!")
                break

            else:
                print("Invalid choice. Please try again.")

        except ValueError:
            print("Invalid input! Please enter the correct value.")

        except Exception as error:
            print("An unexpected error occurred:", error)


if __name__ == "__main__":
    main()
