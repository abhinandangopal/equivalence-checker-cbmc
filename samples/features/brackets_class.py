class Stack:
    def __init__(self):
        self.items = []

    def push(self, x: int):
        self.items.append(x)

    def pop(self) -> int:
        return self.items.pop()

    def empty(self) -> bool:
        return len(self.items) == 0


def balanced(s: str) -> bool:
    st = Stack()
    for c in s:
        if c == '(':
            st.push(1)
        elif c == ')':
            if st.empty():
                return False
            st.pop()
    return st.empty()
