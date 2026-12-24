int linear_search(int a[], int n, int key)
{
  int i;
  for (i = 1; i < n; i++)
  {
    if (a[i] == key)
      return i;
  }

  return -1;
}


