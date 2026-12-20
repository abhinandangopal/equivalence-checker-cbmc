#include <stdio.h>

int main(void)
{
    int marks;
    printf("Enter marks: ");
    scanf("%d", &marks);
    if (marks < 0 || marks > 100)
        printf("invalid\n");
    else if (marks >= 90)
        printf("grade A\n");
    else if (marks >= 75)
        printf("grade B\n");
    else if (marks >= 50)
        printf("grade C\n");
    else
        printf("fail\n");
    return 0;
}
