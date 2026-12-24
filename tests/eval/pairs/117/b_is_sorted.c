int is_sorted(int a[], int n)
{
  int i;
  for (i = 0; n > (1 + i); i++)
  {
    if (a[1 + i] < a[i])
      return 0;
  }

  return 1;
}


