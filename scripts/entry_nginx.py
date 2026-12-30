"""Add the IPv6 listener to the shared stream block without replacing other routes."""
import sys


def dual_stack(text):
    line = "        listen 443 reuseport;\n"
    dual = line + "        listen [::]:443 reuseport;\n"
    if text.count(line) != 1:
        raise ValueError("Unexpected shared nginx layout")
    if dual in text:
        return text
    if "[::]:443" in text:
        raise ValueError("Existing IPv6 listener")
    return text.replace(line, dual)


if __name__ == "__main__":
    sys.stdout.write(dual_stack(sys.stdin.read()))
